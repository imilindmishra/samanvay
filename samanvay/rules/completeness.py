"""Completeness, edition and meta rules (T-25): C18 editions, C21 schedules, C22 volumes, C22-REF volumes referred
to as attached but not submitted, C29 foreign references, C40 revision tags, C41 unread pages.

These rules read only the store. Gaps: Schedule B section headings are not extracted (C21 Schedule B items).
"""
import hashlib
import re
from itertools import groupby
import tomllib
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from samanvay import db
from samanvay.rules.engine import ROOT, NotVerifiable, finding, not_verifiable, num, passed

EDITIONS = ROOT / "rules" / "editions.toml"
SCHEDULES = ["SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D"]


def _docs(ctx):
    return ctx.c.execute("SELECT * FROM document WHERE run_id=? ORDER BY id", (ctx.run_id,)).fetchall()


# ---------- C18 ----------
def _code_key(code):
    code = re.sub(r"\s+", "", str(code or ""))
    return "MoRTH" if code.upper().startswith("MORTH") else code.upper()


def _as_of(ctx):
    started = (ctx.c.execute("SELECT started FROM run WHERE id=?", (ctx.run_id,)).fetchone() or [""])[0] or ""
    try:
        return date.fromisoformat(started[:10])
    except ValueError:
        return date.today()


def _project_lanes(ctx):
    vals = [int(v) for v in (num(f) for f in ctx.facts("param", "lanes")) if v]
    return Counter(vals).most_common(1)[0][0] if vals else None


def c18_editions(ctx):
    ed = tomllib.loads(EDITIONS.read_text(encoding="utf-8"))
    codes = {_code_key(k): v for k, v in ed["codes"].items()}
    cites = defaultdict(list)  # (code, edition text) -> facts
    for ent in ("code", "code_ref"):
        for f in ctx.facts(ent, "edition"):
            if f["key_struct"]:
                code, v = _code_key(f["key_struct"]), f["value"]
                if code == "MoRTH" and v is not None and re.search(r"\d+", str(v)):
                    v = re.search(r"\d+", str(v)).group()  # '5th Revision' and '5' are the same citation
                cites[(code, str(v) if v is not None else None)].append(f)
    if not cites:
        raise NotVerifiable("missing input: code.edition / code_ref.edition (no code citations extracted)")
    lanes = _project_lanes(ctx)
    for (code, edtxt), fs in sorted(cites.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        ev = [f["id"] for f in fs]
        if edtxt is None:
            ctx.examined += 1
            continue
        if code == "MoRTH":
            yield from _morth(ctx, ed["MoRTH"], edtxt, fs)
            continue
        key = f"code_edition:{code}-{edtxt}"
        spec = codes.get(code)
        m = re.search(r"(19|20)\d\d", edtxt)
        if spec is None or not m:
            yield not_verifiable(f"no current edition of {code} in the register", key=key, evidence=ev)
            continue
        year, cur = int(m.group()), int(spec["current"])
        if year < cur and ctx.clause(spec["row"])["status"] != "VERIFIED":  # newer edition itself not verified
            yield not_verifiable(f"{code}-{year} may be superseded by {code}-{cur} (register {spec['row']} is "
                                 f"{ctx.clause(spec['row'])['status']})", key=key, evidence=ev)
        elif year < cur:
            yield finding(f"{code}-{year} is cited; the current edition is {code}-{cur}",
                          observed=f"{code}-{year} ({len(fs)} citation(s))", required=f"{code}-{cur}",
                          key=key, clauses=[spec["row"]], evidence=ev)
        elif year > cur:
            yield not_verifiable(f"{code}-{year} is newer than the register's {code}-{cur}", key=key, evidence=ev)
        else:
            yield passed(key=key, evidence=ev)
        if spec.get("max_lanes"):
            sch = [f for f in fs if f["source_role"] in ("SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D")]
            if sch and lanes is None:
                yield not_verifiable(f"number of lanes unknown; scope of {code} not checked", key=f"code_edition:{code}@scope")
            elif sch and lanes > spec["max_lanes"]:
                roles = ", ".join(sorted({f["source_role"] for f in sch}))
                yield finding(f"{code} (manual for up to {spec['max_lanes']}-lane highways) is cited in {roles} of a "
                              f"{lanes}-lane project; confirm it is used only where the four-lane manual allows it "
                              f"(e.g. service roads, two-lane hill sections)",
                              observed=f"{code}-{edtxt} in {roles}", required=f"the manual for {lanes}-lane highways",
                              key=f"code_edition:{code}@scope", clauses=[spec["row"]], evidence=[f["id"] for f in sch])


def _morth(ctx, spec, edtxt, fs):
    rev = re.search(r"\d+", edtxt)
    key = f"code_edition:MoRTH-{edtxt}"
    if not rev:
        ctx.examined += 1
        return
    eff = date.fromisoformat(str(ctx.param("morth_6th_rev_effective")))
    if int(rev.group()) < int(spec["current"]) and _as_of(ctx) >= eff:
        yield finding(f"MoRTH Specifications revision {rev.group()} cited; revision {spec['current']} applies to "
                      f"tenders received from {eff.isoformat()}", observed=f"MoRTH revision {rev.group()}",
                      required=f"MoRTH revision {spec['current']}", key=key, clauses=[spec["row"]],
                      evidence=[f["id"] for f in fs])
    else:
        yield passed(f"MoRTH revision {rev.group()} valid for tenders received before {eff.isoformat()}", key=key,
                     evidence=[f["id"] for f in fs])


# ---------- C21 ----------
# Appendix 2 items of IRC:SP:84-2019 (what Schedules B and C must specify) and the facts that show the item is there.
SCH_ITEMS = [("SCHEDULE_B", "intersections (SP:84 2.12.1)", "junction", None),
             ("SCHEDULE_B", "structures to build, widen or reconstruct (7.3)", "structure", None),
             ("SCHEDULE_B", "service roads (2.12.2)", "service_road", None),
             ("SCHEDULE_B", "right of way (2.3)", "row_width", None),
             ("SCHEDULE_B", "cross-section / median per stretch (2.5.1)", "tcs_row", None),
             ("SCHEDULE_C", "toll plaza (10.1)", "facility", "toll_plaza"),
             ("SCHEDULE_C", "lighting (12.5)", "facility", "lighting"),
             ("SCHEDULE_C", "truck lay-byes (12.6.1)", "facility", "truck_layby"),
             ("SCHEDULE_C", "bus bays / bus shelters (12.7)", "facility", "bus_bay"),
             ("SCHEDULE_C", "rest areas (12.9)", "facility", "rest_area")]
ALSO = {"bus_bay": {"bus_shelter"}}   # SP:84 12.7 covers bus bays and passenger shelters in one item
# C21's own evidence patterns for the Schedule C items outside Schedule C (estimate lines, provision sentences); one
# entry per Schedule C item above (C19's FACILITY_RX has no lighting and is not changed here)
C21_RX = [("toll_plaza", r"toll\s*-?\s*(?:plaza|booth|gate)"),
          ("lighting", r"lighting|high\s*-?\s*mast|street\s*-?\s*lights?|luminaires?"),
          ("truck_layby", r"truck\s*-?\s*lay"),
          ("bus_bay", r"bus\s*-?\s*(?:lay\s*-?\s*)?bays?|(?:bus|passenger)\s*(?:stop\s*)?shelters?"),
          ("rest_area", r"\brest\s*areas?\b|\bwayside\s*amenit")]


def _unread_pages(ctx, role):
    return ctx.c.execute("SELECT COUNT(*) FROM page p JOIN document d ON d.id=p.doc_id WHERE d.run_id=? AND "
                         f"(p.role=? OR (p.role IS NULL AND d.role=?)) AND p.kind IN ({','.join('?' * len(UNREAD))})",
                         (ctx.run_id, role, role, *UNREAD)).fetchone()[0]


def _elsewhere(ctx):
    """{facility type: [(fact id, where)]}: the facility shown outside Schedule C: a Schedule B facility row, a priced
    estimate line matched by C21_RX, or a provision sentence (subject matched by C21_RX) in another document's text."""
    from samanvay.extract.sch_cd import provisions
    from samanvay.rules.consistency import _estimate_lines
    out = defaultdict(list)
    for f in ctx.facts("facility", "type", "SCHEDULE_B"):
        out[str(f["value"]).replace("_lay_bye", "_layby")].append((f["id"], f"Schedule B p.{f['page']}"))
    for r in _estimate_lines(ctx):
        d = str(r["description"]["value"] or "")
        q = num(r["qty"]) if "qty" in r else None
        for t, rx in C21_RX:
            if q and q > 0 and re.search(rx, d, re.I):
                out[t].append((r["description"]["id"], f"estimate item {r['description']['key_struct'] or ''}".strip()))
    for f in ctx.facts("page", "text"):
        if "SCHEDULE_C" in (f["source_role"], f["doc_role"]):
            continue
        for _, t, _ in provisions(str(f["value"] or ""), C21_RX):
            out[t].append((f["id"], f"{f['source_role']} p.{f['page']}"))
    return out


def c21_schedule_completeness(ctx):
    roles = {d["role"] for d in _docs(ctx)} | {r[0] for r in ctx.c.execute(  # + schedules inside a combined PDF
        "SELECT DISTINCT role FROM page WHERE doc_id IN (SELECT id FROM document WHERE run_id=?)", (ctx.run_id,))}
    if not roles & set(SCHEDULES):
        raise NotVerifiable("no schedule (A-D) in the package")
    for s in SCHEDULES:
        if s in roles:
            yield passed(key=f"missing_section:{s}")
        else:
            yield finding(f"{s.replace('_', ' ').title()} is not in the package", observed="not found",
                          required=f"{s.replace('_', ' ').title()} (IRC:SP:84 Appendix 2)", key=f"missing_section:{s}")
    others = None
    for role, label, ent, ftype in SCH_ITEMS:
        if role not in roles:
            continue
        key = f"missing_section:{role}/{ent if ftype is None else ftype}"
        want = {ftype} | ALSO.get(ftype, set())
        rows = [f for f in ctx.facts(ent, role=role)
                if ftype is None or (f["attribute"] == "type" and str(f["value"]).replace("_lay_bye", "_layby") in want)]
        if ftype is not None:   # Sch C headings, classified tables, provision sentences (sch_cd.sch_c_sections)
            rows += [f for f in ctx.facts("facility_section", "type", role) if str(f["value"]) in want]
        if rows:
            yield passed(key=key, evidence=[rows[0]["id"]])
            continue
        heads = ctx.facts("section", "heading", role) if ftype is not None else []
        if len(heads) < int(ctx.param("min_headings")):   # Schedule C not convincingly read (Schedule B: never)
            yield not_verifiable(f"{label} not found in {role} by the extractor ({len(heads)} numbered section "
                                 f"heading(s) read from it); check the schedule", key=key)
            continue
        unread = _unread_pages(ctx, role)
        if unread:
            yield not_verifiable(f"{label} not found in {role}, but {unread} page(s) of it have no text layer and were "
                                 f"not read; check the schedule", key=key)
            continue
        if others is None:
            others = _elsewhere(ctx)
        ev = [x for t in sorted(want) for x in others.get(t, [])]
        if ev:
            where = ", ".join(dict.fromkeys(w for _, w in ev[:8]))
            yield finding(f"{label}: {role} has no section, table or provision sentence for it ({len(heads)} numbered "
                          f"headings read), but other documents provide it ({where})",
                          observed=f"not in {role}; provided in {where}", required=f"{label} specified in {role}",
                          key=key, evidence=[i for i, _ in ev[:20]] + [heads[0]["id"]])
        else:
            yield passed(f"{label}: no section in {role} and no other document provides it", key=key,
                         evidence=[heads[0]["id"]])


# ---------- C22 ----------
# NHAI DPR RFP 2017 sec. 10.9 volumes that role detection can recognise (research/domain.md 1.2)
VOLUMES = {"MAIN_REPORT": "Vol I Main Report", "PAVEMENT_REPORT": "Vol II Design Report (pavement design)",
           "COST_ESTIMATE": "Vol VII Cost Estimate", "PLAN_PROFILE": "Vol IX plan and profile drawings",
           "TCS_DRAWINGS": "Vol IX typical cross-section drawings", "GAD": "Vol IX structure drawings (GAD)"}


def _ref_params():
    """C22-REF's phrase data (ruleset.toml), so C22 can leave a referred volume to C22-REF; None without that rule."""
    from samanvay.rules.engine import load_rules
    return next((r["params"] for r in load_rules()[0] if r["id"] == "C22-REF"), None)


def c22_volume_completeness(ctx):
    docs = _docs(ctx)
    if not docs:
        raise NotVerifiable("no documents in the run")
    roles = {d["role"] for d in docs}
    missing = [r for r in VOLUMES if r not in roles]
    ref = _ref_params() if missing else None
    referred = _referred(ctx, ref) if ref else {}
    for role, vol in VOLUMES.items():
        if role in roles:
            yield passed(key=f"missing_section:{role}")
        elif referred.get(role):   # reported once, by C22-REF, with the pages that say it is attached
            ctx.examined += 1
        else:
            yield finding(f"{vol} is not in the package", observed="not found", required=f"{vol} (NHAI RFP sec. 10.9)",
                          key=f"missing_section:{role}")
    yield not_verifiable("materials, environment, technical specification, rate analysis and BOQ volumes are not "
                         "recognised by role detection; check them manually", key="missing_section:other_volumes")


# ---------- C22-REF ----------
_SENTENCE = re.compile(r"[.;]\s+(?=[A-Z(])|\n\s*\n")
_NIL_LIST = re.compile(r"(?im)^\s*(?:nil|none|not\s+applicable)\s*\.?\s*$")   # a list stated empty
_CLAUSE = re.compile(r"\n\s*\d+(?:\.\d+)+\s")
_NOT_YET = re.compile(r"(?i)\b(?:not|be|being)\s+(?:\w+\s+)?$")   # "not attached", "shall be enclosed": no statement


def _attached_mentions(text, rx, attach, window, next_page=""):
    """Mentions matching rx stated as attached / enclosed / appended in the same sentence (within window chars).
    next_page: the following page's text, for a list that starts there."""
    for m in rx.finditer(text):
        a = max([x.end() for x in _SENTENCE.finditer(text, 0, m.start())] + [m.start() - window, 0])
        b = min(next((x.start() + 1 for x in _SENTENCE.finditer(text, m.end())), len(text)), m.end() + window)
        for w in attach.finditer(text, a, b):
            if _NOT_YET.search(text[max(a, w.start() - 30):w.start()]):
                continue
            if re.match(r"\s*:", text[w.end():]):      # introduces a list: a list stated Nil refers to no drawing
                rest = text[w.end():]
                rest = rest + "\n" + next_page if not rest.strip(" \n:") else rest     # list continues overleaf
                nxt = _CLAUSE.search(rest)
                if _NIL_LIST.search(rest, 0, min(nxt.start() if nxt else len(rest), 400)):
                    continue
            yield m
            break


def _referred(ctx, params):
    """{volume role: [page.text facts that state it is attached]} for the volume phrases of C22-REF's params."""
    attach, window = re.compile(params["attach_rx"]), int(params["window_chars"])
    texts = ctx.facts("page", "text")
    pages = {(f["source_role"], f["page"]): str(f["value"] or "") for f in texts}
    out = {}
    for role, pattern in sorted(params["volumes"].items()):
        rx = re.compile(pattern)
        out[role] = [f for f in texts if f["source_role"] != role and next(
            _attached_mentions(str(f["value"] or ""), rx, attach, window,
                                                             pages.get((f["source_role"], (f["page"] or 0) + 1), "")), None)]
    return out


def c22_referred_volumes(ctx):
    """A drawing volume that the schedules / reports say is attached, enclosed or appended must be in the package.
    When it is missing, this finding replaces C22's for that role (one missing volume, one finding)."""
    if not ctx.facts("page", "text"):
        raise NotVerifiable("missing input: page.text (no PDF page text extracted)")
    roles = {d["role"] for d in _docs(ctx)} | {r[0] for r in ctx.c.execute(
        "SELECT DISTINCT role FROM page WHERE doc_id IN (SELECT id FROM document WHERE run_id=?)", (ctx.run_id,))}
    any_ref = False
    for role, refs in _referred(ctx, {k: ctx.param(k) for k in ("volumes", "attach_rx", "window_chars")}).items():
        if not refs:
            continue
        any_ref = True
        key = f"missing_section:{role}@referred"
        where = ", ".join(f"{r} p.{','.join(str(f['page']) for f in fs)}"
                          for r, fs in groupby(sorted(refs, key=lambda f: (f["source_role"] or "", f["page"] or 0)),
                                               key=lambda f: f["source_role"]))
        if role in roles:
            yield passed(f"{role} is referred to as attached ({where}) and is in the package", key=key,
                         evidence=[refs[0]["id"]])
            continue
        vol = VOLUMES.get(role, role.replace("_", " ").title())
        yield finding(f"{vol} are referred to as attached / enclosed on {len(refs)} page(s), but no such document is "
                      f"in the package", observed=f"referred to as attached: {where}; document not found",
                      required=f"{vol} submitted with the package", key=key, evidence=[f["id"] for f in refs[:20]])
    if not any_ref:
        yield passed("no page refers to an attached drawing volume of a checked kind",
                     key="missing_section:referred_volumes")


# ---------- C29 ----------
# same line only (page text joins table cells with newlines: 'NH \n10.0' is a road-width column); not inside a file
# number ('RW/NH-2923/02/2019'); not a decimal
NH = re.compile(r"(?<!/)\bN\.?[ \t]?H\.?[ \t]*[-–:]?[ \t]*(?:No\.?[ \t]*)?(\d{1,4}[A-Z]{0,2})\b(?!\.\d)")


# a stated reason next to the mention: a connecting / parent highway, or a title naming several packages
REASON = re.compile(r"(?i)\bspur\b|\bjunction|\bmeet(?:s|ing)?\b|\bconnect(?:s|ing|ed|ion)?\b|\bintersect|"
                    r"\bcross(?:es|ing)\b|\bjoin(?:s|ing)?\b|\btake[sn]?[ -]off\b|\btakes off\b|\bterminat|"
                    r"\b(?:starts?|ends?|begins?|off)\s+(?:at|from|on)\b|\(ii\)|\badjacent\b|\bpreceding\b|"
                    r"\bsucceeding\b|\bvia\b|\bdiver(?:t|sion)|\bcorridor\s+on\b|chainage\s*\(\s*N\.?\s*H")
REASON_CHARS = 80


def _explained(text, m):
    return bool(REASON.search(text[max(0, m.start() - REASON_CHARS): m.end() + REASON_CHARS]))


def c29_foreign_names(ctx):
    seen = defaultdict(list)  # NH number -> fact ids whose source text mentions it
    bare = defaultdict(list)  # NH number -> fact ids with a mention that gives no reason
    related = set()           # NH numbers that at least one mention in the package explains
    # extractor snippets (one per extract) plus the full page text of samanvay.extract.pagetext (page.text facts)
    # plus slide text that is not shown (slide.hidden_text: full paragraph)
    hidden = set()   # fact ids of text not shown on its slide
    for f in ctx.c.execute("SELECT MIN(f.id) id, COALESCE(MAX(CASE WHEN (f.entity='page' AND f.attribute='text') OR "
                           "(f.entity='slide' AND f.attribute='hidden_text') THEN f.value END), e.text) text, "
                           "MAX(f.entity='slide' AND f.attribute='hidden_text') hid FROM fact f "
                           "JOIN extract e ON e.id=f.extract_id "
                           "JOIN document d ON d.id=e.doc_id WHERE d.run_id=? GROUP BY e.id", (ctx.run_id,)):
        t = f["text"] or ""
        if f["hid"]:
            hidden.add(f["id"])
        for n in set(NH.findall(t)):
            seen[n].append(f["id"])
            ok = [_explained(t, m) for m in NH.finditer(t) if m.group(1) == n]
            if any(ok):
                related.add(n)
            if not all(ok):
                bare[n].append(f["id"])
    names = Counter(n for d in _docs(ctx) for n in set(NH.findall(Path(d["rel_path"]).stem)))
    total = Counter({n: len(ids) for n, ids in seen.items()}) + names
    if not total:
        raise NotVerifiable("no NH number found in file names or extracted text")
    own = total.most_common(1)[0][0]
    for n, ids in sorted(seen.items()):
        if n == own:
            ctx.examined += len(ids)
            continue
        if n in related:   # a mention somewhere in the package names a reason (spur of, junction with, ...)
            yield passed(f"NH-{n} is stated to be a connecting or related highway", key=f"foreign_text:NH-{n}",
                         evidence=ids[:5])
            continue
        ids = bare[n]
        unseen = sum(i in hidden for i in ids)
        note = (f", {unseen} of them in slide text that is not shown (hidden, under a picture or in its fill colour)"
                if unseen else "")
        yield finding(f"NH-{n} is mentioned, but the package is about NH-{own}: check for text copied from another "
                      f"project", observed=f"NH-{n} ({len(ids)} mention(s) with no stated reason{note})",
                      required=f"references to NH-{own} only, or a stated reason (e.g. a connecting highway)",
                      key=f"foreign_text:NH-{n}", evidence=ids)
    yield passed(f"project highway NH-{own}", key="foreign_text:own_nh")


# ---------- C40 ----------
REV = re.compile(r"(?i)(?:\brev(?:ision)?[\s._-]*(?:no\.?\s*)?R?|(?<![A-Za-z0-9])R)(\d{1,2})(?!\d)")
DATE = re.compile(r"(?<!\d)(\d{1,2})[.\-/](\d{1,2})[.\-/](20\d\d)(?!\d)")


# title blocks / cover pages: 'REV: R0', 'Revision R2, 01-12-2026', 'DATE: 15-03-2025' (a bare 'R2' is too common;
# 'dated 08.04.2022' is a cited circular, not the document date)
REV_TXT = re.compile(r"(?i)\brev(?:ision)?\b\.?\s*(?:no\.?)?\s*[:.\-]?\s*R?(\d{1,2})\b")
DATE_TXT = re.compile(r"(?i)(?:\bdate\b|\brev(?:ision)?\b[^\n]{0,15}?)\s*[:.,\-]?\s*"
                      r"(\d{1,2})[.\-/](\d{1,2})[.\-/](20\d\d)(?!\d)")


def _date(dd, mm, yy):
    try:
        return date(int(yy), int(mm), int(dd))
    except ValueError:
        return None


def _page_tags(ctx):
    """{doc_id: (most common page revision, fact id), ...}, same for dates, from page.text facts."""
    revs, dates = defaultdict(Counter), defaultdict(Counter)
    first = {}
    for f in ctx.facts("page", "text"):
        t = str(f["value"] or "")
        for m in REV_TXT.finditer(t):
            revs[f["doc_id"]][int(m.group(1))] += 1
            first.setdefault((f["doc_id"], "r", int(m.group(1))), f["id"])
        for m in DATE_TXT.finditer(t):
            dt = _date(*m.groups())
            if dt:
                dates[f["doc_id"]][dt] += 1
                first.setdefault((f["doc_id"], "d", dt), f["id"])
    pick = lambda cnt, kind: {d: (v, first[(d, kind, v)]) for d, c in cnt.items()
                              for v in [max(c, key=lambda x: (c[x], x))]}
    return pick(revs, "r"), pick(dates, "d")


def _sheet_revisions(ctx):
    """{doc_id: {revision: [page fact ids]}}: each page's current revision (the highest tag in its title block,
    so a revision-history table listing R0..R2 counts as R2)."""
    out = defaultdict(lambda: defaultdict(list))
    for f in ctx.facts("page", "text"):
        tags = [int(m.group(1)) for m in REV_TXT.finditer(str(f["value"] or ""))]
        if tags:
            out[f["doc_id"]][max(tags)].append(f["id"])
    return out


def c40_revision_tags(ctx):
    """Revision numbers are per-deliverable counters, so they are compared inside one document (sheets of a drawing
    set at different revisions); dates are compared across the package (a document much older than the rest)."""
    dates = {}
    _, page_dates = _page_tags(ctx)
    docs = {d["id"]: d for d in _docs(ctx)}
    for d in docs.values():
        name = Path(d["rel_path"]).stem
        for dd, mm, yy in DATE.findall(name):
            if _date(dd, mm, yy):
                dates[d["id"]] = (_date(dd, mm, yy), d, [])
        if d["id"] not in dates and d["id"] in page_dates:
            dates[d["id"]] = (page_dates[d["id"]][0], d, [page_dates[d["id"]][1]])
    sheets = _sheet_revisions(ctx)
    if not sheets and len(dates) < 2:
        raise NotVerifiable("no title-block revision tags, and fewer than two documents carry a date")
    for doc_id, revs in sorted(sheets.items()):
        d = docs.get(doc_id)
        if d is None:
            continue
        key = f"revision_mismatch:{d['role']}"
        if len(revs) < 2:
            yield passed(key=key, evidence=next(iter(revs.values()))[:1])
            continue
        top = max(revs)
        old = sorted(r for r in revs if r != top)
        n_old = sum(len(revs[r]) for r in old)
        yield finding(f"{d['rel_path']}: {n_old} page(s) carry revision {', '.join(f'R{r}' for r in old)} while "
                      f"{len(revs[top])} carry R{top}", observed=", ".join(f"R{r}: {len(revs[r])} page(s)" for r in sorted(revs)),
                      required=f"one revision for the document (R{top}), or confirm the older sheets are current",
                      key=key, evidence=[i for r in old for i in revs[r]][:10] + revs[top][:1])
    if len(dates) >= 2:
        tol = ctx.param("date_tol_days")
        latest = max(dt for dt, _, _ in dates.values())
        for dt, d, ev in dates.values():
            key = f"revision_mismatch:{d['role']}@date"
            if (latest - dt).days > tol:
                yield finding(f"{d['rel_path']} is dated {dt.isoformat()}, {(latest - dt).days} days before the latest "
                              f"document ({latest.isoformat()})", observed=dt.isoformat(),
                              required=f"within {tol} days of {latest.isoformat()}", key=key, evidence=ev)
            else:
                yield passed(key=key)


# ---------- C41 ----------
UNREAD = ("raster", "vector-no-text")


def page_ident(nos):
    """Stable identity of a page list: '3-5,9'; a long list becomes a short hash, so a changed list is a new key."""
    nos = sorted(set(int(n) for n in nos))
    runs = [[n for _, n in g] for _, g in groupby(enumerate(nos), key=lambda x: x[1] - x[0])]
    s = ",".join(f"{r[0]}-{r[-1]}" if len(r) > 1 else str(r[0]) for r in runs)
    return s if len(s) <= 40 else "h" + hashlib.sha1(s.encode()).hexdigest()[:10]


def _coverage_fact(ctx, doc, page):
    """Idempotent 'page.not_read' fact so the finding can point at the page (evidence needs a fact)."""
    row = ctx.c.execute("SELECT f.id FROM fact f JOIN extract e ON e.id=f.extract_id WHERE e.doc_id=? AND e.page=? "
                        "AND f.entity='page' AND f.attribute='not_read'", (doc["id"], page["no"])).fetchone()
    if row:
        return row[0]
    return db.add_fact(ctx.c, doc["id"], "page", "not_read", page["kind"], page=page["no"], extractor="coverage",
                       text=f"{page['kind']} page ({page['text_chars']} text characters)", source_role=doc["role"])


def c41_unread_pages(ctx):
    docs = {d["id"]: d for d in _docs(ctx)}
    pages = ctx.c.execute("SELECT * FROM page WHERE doc_id IN (SELECT id FROM document WHERE run_id=?) "
                          "ORDER BY doc_id, no", (ctx.run_id,)).fetchall()
    if not pages:
        raise NotVerifiable("missing input: page table (no PDF pages ingested)")
    ctx.examined += len(pages)
    by_doc = defaultdict(list)
    for p in pages:
        if p["kind"] in UNREAD:
            by_doc[p["doc_id"]].append(p)
    for doc_id, ps in sorted(by_doc.items()):
        d = docs[doc_id]
        kinds = ", ".join(f"{k} x{n}" for k, n in sorted(Counter(p["kind"] for p in ps).items()))
        nos = ", ".join(str(p["no"]) for p in ps)
        yield finding(f"{len(ps)} page(s) of {d['role']} have no text layer and were NOT READ by the checks "
                      f"(pages {nos})", observed=f"{kinds}", required="a searchable (text) copy, or manual review",
                      key=f"unreadable_page:{d['role']}@p{page_ident([p['no'] for p in ps])}",
                      evidence=[_coverage_fact(ctx, d, p) for p in ps])
    yield passed(f"{len(pages) - sum(map(len, by_doc.values()))} of {len(pages)} pages have a text layer",
                 key="unreadable_page:package")
