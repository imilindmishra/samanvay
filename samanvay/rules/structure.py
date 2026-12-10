"""Structure-family rules (T-21): C03 reconciliation, C04 attributes, C14 clearances, C24 duplicates,
C38 culvert class. API: samanvay/rules/engine.py. Schedule B is the reference (it defines the scope).

Records: Sch B facts of one table row share an extract (group by extract, so a duplicate row stays a
separate record); estimate / drawing facts carry one fact per extract (group by key_struct).
Matching: same type family, chainage within match_tol_m, greedy by distance.
P&P (T-16 two-token rule): any callout counts as presence; "missing from P&P" only inside a sheet whose range
is verified; extra callouts and C04 values only when the callout's type and chainage are verified.
"""
import re
from collections import Counter, defaultdict

from samanvay.chainage import format_ch
from samanvay.extract.sch_b import FAMILY
from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, passed

OTHER = {"COST_ESTIMATE": "estimate", "PLAN_PROFILE": "plan_profile"}
GENERIC = {"CULVERT", "SYPHON"}   # kinds named differently across documents: C04 compares their type family only
SYPHON_FAMS = {"bridge", "culvert"}  # a canal syphon is listed as a bridge in Sch B, often as a box in estimates
UNDERPASS = {"VUP": "vup", "LVUP": "lvup", "SVUP": "svup"}
_SPAN = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)", re.I)


def _v(rec, attr):
    f = rec["f"].get(attr)
    return None if f is None else f["value"]


def _n(rec, attr):
    try:
        return float(_v(rec, attr))
    except (TypeError, ValueError):
        return None


def records(ctx, role):
    """Structure records of one document role (dicts: key, type, family, ch, f={attr: fact}, nv={attrs})."""
    facts = ctx.facts("structure", None, role)
    one_per_extract = all(n == 1 for n in Counter(f["extract_id"] for f in facts).values())
    groups = defaultdict(lambda: ({}, set()))
    for f in facts:
        fs, nv = groups[f["key_struct"] if one_per_extract else f["extract_id"]]
        if f["attribute"] == "not_verifiable":       # drawing readers: attribute lacks a second token
            nv.add(str(f["value"]).split(":")[0])
        else:
            fs.setdefault(f["attribute"], f)
    out = []
    for fs, nv in groups.values():
        if not fs:
            continue
        first = next(iter(fs.values()))
        typ = (fs["type"]["value"] if "type" in fs else (first["key_struct"] or "").split("@")[0]) or None
        ch = first["key_chainage_m"]
        if ch is None and "chainage_m" in fs:
            ch = ctx.num(fs["chainage_m"])
        out.append({"key": first["key_struct"] or f"{typ}@{ch}", "type": typ, "role": role,
                    "family": _v({"f": fs}, "type_family") or FAMILY.get(typ), "f": fs, "nv": nv,
                    "ch": None if ch is None else int(ch), "id": fs.get("type", first)["id"]})
    return sorted(out, key=lambda r: (r["ch"] is None, r["ch"] or 0, r["key"], r["id"]))


def _fams(rec):
    return SYPHON_FAMS if rec["type"] == "SYPHON" else {rec["family"]}


def match(a, b, tol):
    """Greedy one-to-one match by chainage distance within tol, same type family -> (pairs, a_only, b_only)."""
    cands = sorted((abs(x["ch"] - y["ch"]), i, j) for i, x in enumerate(a) for j, y in enumerate(b)
                   if x["ch"] is not None and y["ch"] is not None and _fams(x) & _fams(y)
                   and abs(x["ch"] - y["ch"]) <= tol)
    ua, ub, pairs = set(), set(), []
    for _, i, j in cands:
        if i not in ua and j not in ub:
            ua.add(i); ub.add(j); pairs.append((a[i], b[j]))
    return pairs, [x for i, x in enumerate(a) if i not in ua], [y for j, y in enumerate(b) if j not in ub]


def spans(text):
    """'4x30+4x35' -> [30, 30, 30, 30, 35, 35, 35, 35] (sorted); None when unreadable."""
    terms = _SPAN.findall(str(text or ""))
    return sorted(float(s) for n, s in terms for _ in range(int(n))) if terms else None


def _sch_b(ctx):
    sb = records(ctx, "SCHEDULE_B")
    if not sb:
        raise NotVerifiable("missing input: structure (SCHEDULE_B)")
    return sb


def _design_ch(rec):
    return rec["ch"] is not None and _v(rec, "chainage_system") != "existing"


def _usable(rec):
    return rec["ch"] is not None and not ({"chainage_m", "type"} & rec["nv"])


def _others(ctx, attr):
    """(role, side label, records with a chainage) for the estimate and P&P; an absent document -> NOT_VERIFIABLE."""
    out, nvs = [], []
    for role, side in OTHER.items():
        recs = [r for r in records(ctx, role) if r["ch"] is not None]
        if recs:
            out.append((role, side, recs))
        else:
            nvs.append(not_verifiable(f"no structure facts read from the {side.replace('_', ' & ')} "
                                      f"(document absent or not extracted)", key=f"{attr}:{role}"))
    return out, nvs


def pp_sheets(ctx):
    """[(from_m, to_m, fact id)] of main-line P&P sheets whose chainage range is verified (two tokens)."""
    sheets, bad = defaultdict(dict), set()
    for f in ctx.facts("pp_sheet", None, "PLAN_PROFILE"):
        k = (f["doc_id"], f["page"])
        if f["attribute"] == "not_verifiable":
            bad.add(k)
        else:
            sheets[k].setdefault(f["attribute"], f)
    return [(ctx.num(s["from_m"]), ctx.num(s["to_m"]), s["from_m"]["id"]) for k, s in sheets.items()
            if k not in bad and "from_m" in s and "to_m" in s and (s["kind"]["value"] if "kind" in s else "main") == "main"]


def c03_structure_reconciliation(ctx):
    tol = ctx.param("match_tol_m")
    sb = _sch_b(ctx)
    others, nvs = _others(ctx, "structure_missing")
    yield from nvs
    no_ch = [r for r in sb if r["ch"] is None]
    if no_ch:
        yield not_verifiable(f"{len(no_ch)} Schedule B structure(s) without a chainage cannot be matched",
                             key="structure_missing:SCHEDULE_B", evidence=[r["id"] for r in no_ch])
    sb = [r for r in sb if r["ch"] is not None]
    for role, side, recs in others:
        name = "cost estimate" if role == "COST_ESTIMATE" else "plan & profile"
        pp = role == "PLAN_PROFILE"
        sheets = pp_sheets(ctx) if pp else None
        pairs, sb_only, ot_only = match(sb, recs, tol)
        fams = set().union(*map(_fams, recs))
        for fam in sorted({str(r["family"]) for r in sb_only if not _fams(r) & fams}):
            yield not_verifiable(f"the {name} lists no {fam} structures individually; not compared",
                                 key=f"structure_missing:{fam}@{role}")
        uncovered = []
        for r in sb_only:
            if not _fams(r) & fams:
                continue
            ch = format_ch(r["ch"])
            if not _design_ch(r):    # existing chainage: absence within the tolerance proves nothing
                yield not_verifiable(f"{r['type']} at {ch} is given at an existing chainage; not matched",
                                     key=f"structure_missing:{r['key']}", chainage_m=r["ch"], evidence=[r["id"]])
                continue
            if _v(r, "disposition") == "retain":
                yield not_verifiable(f"{r['type']} at {ch} is retained; no {name} entry expected",
                                     key=f"structure_missing:{r['key']}", chainage_m=r["ch"], evidence=[r["id"]])
                continue
            ev = [(r["id"], "schedule_b")]
            if pp:   # absence on a drawing counts only inside a sheet whose range is verified
                sheet = next((s for s in sheets if s[0] <= r["ch"] <= s[1]), None)
                if sheet is None:
                    uncovered.append(r["id"]); continue
                ev.append((sheet[2], side))
            yield finding(f"{r['type']} at Ch. {ch} is in Schedule B but not in the {name} (none within {tol} m)",
                          observed=f"Schedule B: {r['type']} at {ch}; {name}: none", required=
                          f"the same structure in the {name}", key=f"structure_missing:{r['key']}",
                          chainage_m=r["ch"], evidence=ev, severity="Major" if pp else "Critical")
        if uncovered:
            yield not_verifiable(f"{len(uncovered)} Schedule B structure(s) not on any P&P sheet with a verified "
                                 f"chainage range", key="structure_missing:PLAN_PROFILE.sheets", evidence=uncovered)
        for r in ot_only:
            if pp and not _usable(r):     # a single-token callout is not enough to claim an extra structure
                ctx.examined += 1; continue
            ch = format_ch(r["ch"])
            yield finding(f"{r['type']} at Ch. {ch} is in the {name} but not in Schedule B (none within {tol} m)",
                          observed=f"{name}: {r['type']} at {ch}; Schedule B: none",
                          required="every structure listed in Schedule B", key=f"structure_missing:{r['key']}",
                          chainage_m=r["ch"], evidence=[(r["id"], side)])
        for a, b in pairs:
            yield passed(key=f"structure_missing:{a['key']}", chainage_m=a["ch"],
                         evidence=[(a["id"], "schedule_b"), (b["id"], side)])


def _cmp(ctx, a, b, side, p=None):
    """C04 outcomes for one matched pair (a = Schedule B record)."""
    p, ch, out = p or ctx.params, a["ch"], []
    name = {"estimate": "estimate", "schedule_a": "Schedule A"}.get(side, "plan & profile")

    def emit(attr, ok, fa, fb, va, vb, what, **kw):
        ev = [(a["f"][fa]["id"], "schedule_b"), (b["f"][fb]["id"], side)]
        key = f"{attr}:{a['key']}"
        if ok:
            out.append(passed(key=key, chainage_m=ch, evidence=ev))
        else:
            out.append(finding(f"{what} of the {a['type']} at Ch. {format_ch(ch)} differs: Schedule B {va}, "
                               f"{name} {vb}", observed=f"{name}: {vb}", required=f"Schedule B: {va}",
                               key=key, chainage_m=ch, evidence=ev, **kw))

    if a["type"] and b["type"] and "type" not in b["nv"]:
        if not {a["type"], b["type"]} & GENERIC:
            emit("structure_type", a["type"] == b["type"], "type", "type", a["type"], b["type"], "Type")
        else:   # a generic kind (culvert, syphon) is named differently across documents: compare the family only
            fa, fb = a["family"], b["family"]
            if fa and fb:
                emit("structure_type", fa == fb, "type", "type", f"{a['type']} ({fa})", f"{b['type']} ({fb})",
                     "Type family", severity="Minor")
    sa, sb_ = spans(_v(a, "span_arrangement")), spans(_v(b, "span_arrangement"))
    if sa and sb_ and not {"span_arrangement", "n_spans", "span_m"} & b["nv"]:
        ok = len(sa) == len(sb_) and all(abs(x - y) <= p["span_tol_m"] for x, y in zip(sa, sb_))
        emit("span_arrangement", ok, "span_arrangement", "span_arrangement", _v(a, "span_arrangement"),
             _v(b, "span_arrangement"), "Span arrangement")
    wa, wb = _n(a, "width_m"), _n(b, "width_m")
    if wa is not None and wb is not None and "width_m" not in b["nv"]:
        emit("structure_width", abs(wa - wb) <= p["width_tol_m"], "width_m", "width_m", f"{wa:g} m", f"{wb:g} m",
             "Width")
    la, lb = _n(a, "overall_length_m"), _n(b, "overall_length_m")
    if la is not None and lb is not None and "overall_length_m" not in b["nv"]:
        emit("structure_length", abs(la - lb) <= p["length_tol_m"], "overall_length_m", "overall_length_m",
             f"{la:g} m", f"{lb:g} m", "Overall length")
    ka, kb = _n(a, "skew_deg"), _n(b, "skew_deg")     # Sch B '-' is read as 0; a blank on either side abstains
    if ka is not None and kb is not None and "skew_deg" not in b["nv"]:
        deg = lambda k: f"{k:g} deg" if k else "no skew"
        emit("skew", abs(ka - kb) <= p["skew_tol_deg"], "skew_deg", "skew_deg", deg(ka), deg(kb),
             "Skew", severity="Minor")
    return out


A_FAMILY = {"major_bridge": "bridge", "minor_bridge": "bridge", "bridge": "bridge", "culvert": "culvert"}
A_ATTRS = {"deck_width_m": "width_m", "span_text": "span_arrangement"}


def _sch_a_existing(ctx):
    """Schedule A existing bridges/culverts, one record per table row (a chainage can carry an old and a partly built
    structure), as C04 records (width_m, span_arrangement) at their printed chainage."""
    g = defaultdict(dict)
    for f in ctx.facts("existing_structure", None, "SCHEDULE_A"):
        g[f["extract_id"]].setdefault(f["attribute"], f)
    out = []
    for fs in g.values():
        fam, ch = A_FAMILY.get(_v({"f": fs}, "category")), ctx.num(fs["ch_m"]) if "ch_m" in fs else None
        if fam and ch is not None:
            out.append({"key": fs["ch_m"]["key_struct"], "type": None, "family": fam, "ch": int(ch), "nv": set(),
                        "role": "SCHEDULE_A", "f": {A_ATTRS[a]: f for a, f in fs.items() if a in A_ATTRS},
                        "id": fs["ch_m"]["id"]})
    return out


def c04_structure_attributes(ctx):
    tol = ctx.param("match_tol_m")
    sb = [r for r in _sch_b(ctx) if _design_ch(r)]
    others, nvs = _others(ctx, "span_arrangement")
    yield from nvs
    for _, side, recs in others:
        for a, b in match(sb, recs, tol)[0]:
            if _usable(b):      # drawing values only when the callout passed the two-token check
                yield from _cmp(ctx, a, b, side)
            else:
                ctx.examined += 1
    # a retained / rehabilitated structure keeps its existing dimensions: Schedule B must repeat Schedule A's.
    # Same structure = same family, chainage within tolerance AND the same span arrangement; of several such rows
    # (old and partly built bridge at one chainage) the one that agrees, else the nearest, is compared.
    pa = {**ctx.params, "width_tol_m": ctx.param("existing_width_tol_m")}
    exa = _sch_a_existing(ctx)
    for a in (r for r in sb if _v(r, "disposition") in ("retain", "rehab")):
        sa, wa = spans(_v(a, "span_arrangement")), _n(a, "width_m")
        cands = [b for b in exa if _fams(a) & _fams(b) and abs(b["ch"] - a["ch"]) <= tol and sa
                 and spans(_v(b, "span_arrangement")) == sa]
        if not cands:
            ctx.examined += 1
            continue
        b = min(cands, key=lambda b: (wa is None or _n(b, "width_m") is None or abs(wa - _n(b, "width_m")) >
                                      pa["width_tol_m"], abs(b["ch"] - a["ch"])))
        yield from _cmp(ctx, a, b, "schedule_a", pa)


def c14_clearances(ctx):
    sb = _sch_b(ctx)
    for r in sb:
        kind = UNDERPASS.get(r["type"]) or ("overpass" if r["type"] == "VOP" else None)
        if not kind:
            continue
        checks = [("vertical", "vertical_clearance_m", f"{kind}_vertical_m")]
        if kind != "overpass":
            checks.append(("horizontal", "span_m", f"{kind}_horizontal_m"))
        for label, attr, pname in checks:
            key = f"vertical_clearance:{r['key']}" + (":horizontal" if label == "horizontal" else "")
            need, got = ctx.param(pname), _n(r, attr)
            if got is None:
                yield not_verifiable(f"{label} clearance of the {r['type']} at {format_ch(r['ch'])} not stated",
                                     key=key, chainage_m=r["ch"], evidence=[r["id"]])
            elif got < need:
                yield finding(f"{r['type']} at Ch. {format_ch(r['ch'])}: {label} clearance {got:g} m is below the "
                              f"minimum {need:g} m", observed=f"{got:g} m", required=f">= {need:g} m",
                              key=key, chainage_m=r["ch"], evidence=[r["f"][attr]["id"]])
            else:
                yield passed(key=key, chainage_m=r["ch"], evidence=[r["f"][attr]["id"]])


def c24_duplicate_structures(ctx):
    tol = ctx.param("dup_tol_m")
    sb = [r for r in _sch_b(ctx) if r["ch"] is not None]
    flagged = set()
    for i, a in enumerate(sb):
        for b in sb[i + 1:]:
            if b["ch"] - a["ch"] > tol:
                break
            sa, sb_ = _v(a, "span_arrangement"), _v(b, "span_arrangement")
            if a["type"] != b["type"] or (sa and sb_ and spans(sa) != spans(sb_)) or b["id"] in flagged:
                continue
            flagged.add(b["id"])
            ev = [(a["id"], "A"), (b["id"], "B")]
            yield finding(f"{b['type']} at Ch. {format_ch(b['ch'])} looks like a duplicate of the {a['type']} at "
                          f"Ch. {format_ch(a['ch'])} ({b['ch'] - a['ch']} m apart, same type and spans)",
                          observed=f"{a['key']} and {b['key']}", required=f"each structure listed once "
                          f"(no two of the same type within {tol} m)", key=f"duplicate:{b['key']}",
                          chainage_m=b["ch"], evidence=ev)
    for r in sb:
        if r["id"] not in flagged:
            yield passed(key=f"duplicate:{r['key']}", chainage_m=r["ch"], evidence=[r["id"]])


def c38_culvert_class(ctx):
    limit = ctx.param("culvert_max_length_m")
    for r in _sch_b(ctx):
        if r["family"] != "culvert" or r["type"] == "PIPE":    # IRC:5: pipe culverts irrespective of length
            continue
        attr = "overall_length_m" if _n(r, "overall_length_m") is not None else "span_total_m"
        length, key = _n(r, attr), f"culvert_class:{r['key']}"
        if length is None:
            yield not_verifiable(f"length of the culvert at {format_ch(r['ch'])} not stated", key=key,
                                 chainage_m=r["ch"], evidence=[r["id"]])
        elif length > limit:       # clear spans only: the outer-face length is longer still
            yield finding(f"{r['type']} at Ch. {format_ch(r['ch'])} is classed as a culvert but its length "
                          f"({_v(r, 'span_arrangement') or ''} = {length:g} m) exceeds {limit:g} m",
                          observed=f"{length:g} m ({'stated' if attr == 'overall_length_m' else 'sum of spans'})",
                          required=f"<= {limit:g} m for a culvert, else a bridge", key=key, chainage_m=r["ch"],
                          evidence=[r["f"][attr]["id"]])
        else:
            yield passed(key=key, chainage_m=r["ch"], evidence=[r["f"][attr]["id"]])
