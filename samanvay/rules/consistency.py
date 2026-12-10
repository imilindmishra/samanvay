"""Cross-document consistency (T-22): C07 cost, C08 package parameters, C19 facilities, C20 junctions, C36 traffic;
C07-SPLIT cost break-up by component (estimate recap as reference).

Each parameter is gathered from every document that states it; the first document in the rule's authority order
is the reference. Single-valued parameters (design speed, cost figures): every mention must match a reference value
with the same qualifier (ruling/minimum speed, HAM/EPC). Many-valued ones (traffic): a mention that nearly equals a
reference value without matching it is a copying error. Others: a document agrees when any value it states matches.
`matrix(c, run_id)` returns the parameter x document table the UI/docs show.
"""
import re
from collections import defaultdict

from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, num, passed

SCHEDULES_FIRST = ["SCHEDULE_D", "SCHEDULE_B", "SCHEDULE_A", "SCHEDULE_C", "TCS_SCHEDULE", "TCS_DRAWINGS",
                   "PLAN_PROFILE", "GAD", "PAVEMENT_REPORT", "TRAFFIC_REPORT", "MAIN_REPORT", "COST_ESTIMATE",
                   "CURVE_REPORT", "PATSC_PPT"]
ESTIMATE_FIRST = ["COST_ESTIMATE", "MAIN_REPORT", "PATSC_PPT"]
TRAFFIC_FIRST = ["TRAFFIC_REPORT", "MAIN_REPORT", "PATSC_PPT", "PAVEMENT_REPORT"]

# (taxonomy attribute, identity, label, [(entity, attribute)], tolerance kind)
# Project length is C01's and pavement crust / msa are C25's (same discrepancy, other rule): not repeated here.
C07_PARAMS = [("cost", "tpc", "Total Project Cost", [("param", "tpc_cr")], "money"),
              ("cost", "civil_cost", "civil cost", [("param", "civil_cost_cr")], "money"),
              ("cost", "gst", "GST rate", [("param", "gst_pct")], "pct")]
C08_PARAMS = [("design_speed", "design_speed", "design speed", [("param", "design_speed_kmph")], "exact"),
              ("lanes", "lanes", "number of lanes", [("param", "lanes")], "exact"),
              ("project_param", "row_width", "right of way",
               [("param", "row_width_m"), ("param", "row_m"), ("row_width", "width_m")], "width"),
              ("project_param", "carriageway_width", "carriageway width", [("param", "carriageway_width_m")], "width"),
              ("project_param", "lane_width", "lane width", [("param", "lane_width_m")], "width"),
              ("project_param", "paved_shoulder", "paved shoulder width", [("param", "paved_shoulder_m")], "width"),
              ("project_param", "earthen_shoulder", "earthen shoulder width", [("param", "earthen_shoulder_m")],
               "width"),
              ("project_param", "median", "median width", [("param", "median_m")], "width")]
C36_PARAMS = [("traffic", "aadt_veh", "AADT (vehicles/day)", [("param", "aadt_veh")], "exact"),   # counts: exact
              ("traffic", "aadt_pcu", "traffic (PCU/day)", [("param", "aadt_pcu")], "exact"),
              ("traffic", "cvpd", "commercial vehicles per day", [("param", "cvpd")], "exact"),
              ("traffic", "growth_rate", "traffic growth rate", [("param", "growth_rate_pct")], "rel")]

COUNT_UNIT = re.compile(r"(?i)^\s*(nos?\.?|numbers?|each|ls|l\.\s*s\.?|lump\s*sum|sets?|no\.?s\.?)\s*$")
FACILITY_RX = {"bus_bay": r"bus\s*-?\s*(lay\s*-?\s*)?bay", "truck_layby": r"truck\s*-?\s*lay", "toll_plaza": r"toll\s*plaza",
               "rest_area": r"rest\s*area|wayside\s*amenit"}
JUNCTION_RX = re.compile(r"(?i)junction|intersection")
JUNCTION_NOT = re.compile(r"(?i)sign|marking|light|stud|board|kerb|paint|delineat")


def _where(r):
    if r["sheet"]:
        return f"{r['sheet']}!{r['cell']}"
    return f"p.{r['page']}" if r["page"] is not None else "-"


def _decimals(r):
    s = str(r["value"])
    return len(s.split(".", 1)[1].rstrip("0")) if "." in s else 0


def _fmt(v, unit=None):
    s = f"{v:,.4f}".rstrip("0").rstrip(".") if isinstance(v, float) else str(v)
    return f"{s} {unit}" if unit else s


def _close(a, ra, b, rb, kind, ctx):
    p = ctx.params
    if kind == "exact":
        return abs(a - b) < 1e-9
    if kind == "width":
        return abs(a - b) <= p.get("width_tol_m", 0) + 1e-9
    if kind == "rel":
        return abs(a - b) <= abs(b) * p.get("pct_tol", 0) / 100 + 1e-9
    if kind == "pct":
        return abs(a - b) <= p.get("pct_tol", 0) + 1e-9
    # money in crore: Rs tolerance, or the rounding of the less precise printed figure
    tol = max(p.get("money_tol_inr", 0) / 1e7, 0.5 * 10 ** -min(_decimals(ra), _decimals(rb)))
    return abs(a - b) <= tol + 1e-9


EXISTING = re.compile(r"(?i)\bexisting\b")


def _gather(ctx, sources):
    by_role = defaultdict(list)
    for ent, att in sources:
        for r in ctx.facts(ent, att):
            v = num(r)
            # a line about the existing road is not a design parameter of the proposal
            if v is not None and r["source_role"] and not EXISTING.search(r["text"] or ""):
                by_role[r["source_role"]].append((v, r))
    return by_role


# How each parameter's mentions are compared (default "any": a document agrees when one of its values matches):
#   "mention"  every mention must match a reference value of the same qualifier (single-valued parameters)
#   "near"     a mention is flagged only when it nearly equals a reference value without matching it (within
#              near_pct %): a copying error. Used where a document legitimately states many values (traffic by
#              section and year), so a very different value is a different quantity, not a discrepancy.
# Qualifier tags come from the mention's line or sheet name. A mention is compared with other documents' values of
# the same tag; when none states that tag, with all their values, unless the parameter is "strict" (a ruling and a
# minimum design speed are different figures, so an untagged '100' is never compared with an 'at least 80').
STRICT = {("design_speed", "design_speed")}
MODES = {("design_speed", "design_speed"): ("mention", {"min": r"at\s+least|minimum|\bmin\b|restrict|reduc"}),
         ("cost", "tpc"): ("mention", {"HAM": r"\bHAM\b|hybrid", "EPC": r"\bEPC\b"}),
         ("cost", "civil_cost"): ("mention", {"HAM": r"\bHAM\b|hybrid", "EPC": r"\bEPC\b"}),
         ("cost", "gst"): ("mention", {}),
         ("traffic", "aadt_veh"): ("near", {}), ("traffic", "aadt_pcu"): ("near", {}), ("traffic", "cvpd"): ("near", {})}


def _before(r, v):
    """Text of the mention up to its value (qualifiers precede the value; later words belong to other clauses)."""
    t = r["text"] or ""
    m = re.search(rf"(?<![\d.]){re.escape(_fmt(v))}(?![\d])", t)
    return t[:m.start()] if m else t


def tag_of(r, tags, v=None):
    t = f"{r['sheet'] or ''} {_before(r, v) if v is not None else r['text'] or ''}"
    return next((k for k, rx in tags.items() if re.search(rx, t, re.I)), "")


RANGE = r"(?<![\d.]){v}\s*(?:-|–|to)\s*(\d{{2,3}})(?![\d.])"


def _mentions(rows, tags):
    """[(value, row, tag)]; a range 'a-b' with a 'min' tag defined is two mentions: a (min) and b (untagged)."""
    out = []
    for v, r in rows:
        m = re.search(RANGE.format(v=re.escape(_fmt(v))), r["text"] or "") if "min" in tags else None
        if m:
            out += [(v, r, "min"), (float(m.group(1)), r, "")]
        else:
            out.append((v, r, tag_of(r, tags, v)))
    return out


def _txt(rows, unit):
    return ", ".join(sorted({f"{_fmt(v, unit)} ({_where(r)})" for v, r in rows}))


def _mention_outcomes(ctx, attr, ident, label, kind, by_role, roles, mode, tags):
    """Per-mention comparison; the reference for a tag is the first document (in authority order) stating it."""
    near = ctx.params.get("near_pct", 2.0)
    ments = {role: _mentions(by_role[role], tags) for role in roles}
    tagged = defaultdict(lambda: defaultdict(list))   # tag -> role -> [(v, r)]
    for role in roles:
        for v, r, t in ments[role]:
            tagged[t][role].append((v, r))
    for role in roles:
        bad = defaultdict(list)                        # value -> [(v, r, ref rows)]
        ref_role_used = None
        for v, r, t in ments[role]:
            earlier = roles[:roles.index(role)]
            # a qualified mention is compared with the same qualifier where an earlier document states it; an
            # unqualified one with every earlier value (it may be either), except for strict parameters
            if (attr, ident) in STRICT or (t and any(x in tagged[t] for x in earlier)):
                pool = tagged[t]
            else:
                pool = defaultdict(list)
                for tt in tagged.values():
                    for x, rows in tt.items():
                        pool[x] += rows
            ref_role = next((x for x in earlier if x in pool), None)
            if ref_role is None:
                continue                                # nothing earlier states it (the reference itself)
            ref = pool[ref_role]
            ref_role_used = ref_role
            if any(_close(v, r, b, rb, kind, ctx) for b, rb in ref):
                continue
            if mode == "near" and not any(abs(v - b) <= abs(b) * near / 100 for b, _ in ref):
                continue                                # a different quantity, not a copy of this one
            bad[v].append((r, ref_role, ref))
        if ref_role_used is None:
            continue
        key0 = f"{attr}:{ident}@{role}"
        if not bad:
            yield passed(key=key0, evidence=[(r["id"], "A") for _, r in by_role[role]][:10])
            continue
        unit = by_role[role][0][1]["unit"]
        for v, hits in sorted(bad.items()):
            ref_role, ref = hits[0][1], hits[0][2]
            closest = min(ref, key=lambda x: abs(x[0] - v))
            what = "nearly equals but differs from" if mode == "near" else "differs from"
            yield finding(f"{label[0].upper() + label[1:]} {_fmt(v, unit)} in {role} "
                          f"({', '.join(sorted({_where(h[0]) for h in hits}))}) "
                          f"{what} {ref_role}", observed=f"{role}: {_txt([(v, h[0]) for h in hits], unit)}",
                          required=f"{ref_role}: {_txt(ref, unit)}", key=key0,
                          evidence=[(h[0]["id"], "A") for h in hits] + [(closest[1]["id"], "B")])


def compare_params(ctx, specs, order):
    """Yield outcomes for each spec; raises NotVerifiable when no parameter is stated by two documents."""
    compared = 0
    for attr, ident, label, sources, kind in specs:
        by_role = _gather(ctx, sources)
        if len(by_role) < 2:
            continue
        compared += 1
        roles = sorted(by_role, key=lambda x: order.index(x) if x in order else len(order))
        mode, tags = MODES.get((attr, ident), ("any", {}))
        if mode != "any":
            yield from _mention_outcomes(ctx, attr, ident, label, kind, by_role, roles, mode, tags)
            continue
        ref_role, ref = roles[0], by_role[roles[0]]
        unit = ref[0][1]["unit"]
        ref_txt = _txt(ref, unit)
        for role in roles[1:]:
            mine = by_role[role]
            key = f"{attr}:{ident}@{role}"
            if any(_close(a, ra, b, rb, kind, ctx) for a, ra in mine for b, rb in ref):
                yield passed(key=key, evidence=[(r["id"], "A") for _, r in mine])
                continue
            obs = _txt(mine, unit)
            yield finding(f"{label.capitalize()} in {role} differs from {ref_role}", observed=f"{role}: {obs}",
                          required=f"{ref_role}: {ref_txt}", key=key,
                          evidence=[(r["id"], "A") for _, r in mine] + [(r["id"], "B") for _, r in ref])
    if not compared:
        raise NotVerifiable("no parameter is stated in two or more documents: "
                            + ", ".join(sorted({lab for _, _, lab, _, _ in specs})))


def c07_cost_figures(ctx):
    yield from compare_params(ctx, C07_PARAMS, ESTIMATE_FIRST)


def c08_package_parameters(ctx):
    yield from compare_params(ctx, C08_PARAMS, SCHEDULES_FIRST)


def c36_traffic(ctx):
    yield from compare_params(ctx, C36_PARAMS, TRAFFIC_FIRST)


# ---------- C07-SPLIT cost break-up ----------
UNIT_CR = {"INR": 1e-7, "INR lakh": 0.01, "INR Cr": 1.0}   # cost_component units -> crore


def _printed_decimals(r):
    s = str(r["value"])
    return len(s.split(".", 1)[1]) if "." in s else 0


def _components(ctx):
    """Each document's cost break-up line vs the estimate recap line of the same component (any recap: HAM / EPC).
    A component with two lines on one estimate sheet is ambiguous: not compared. Returns the number examined."""
    from samanvay.extract.params import component_of
    tol0 = ctx.params.get("money_tol_inr", 1) / 1e7
    est, per_sheet = defaultdict(list), defaultdict(int)
    for r in ctx.facts("abstract_line", "amount", "COST_ESTIMATE"):
        comp, v = component_of(r["text"] or ""), num(r)
        if comp and v is not None:
            est[comp].append((v / 1e7, r))
            per_sheet[(comp, r["sheet"])] += 1
    docs = defaultdict(list)
    for r in ctx.facts("cost_component", "amount"):
        v = num(r)
        if v is not None and r["source_role"] not in (None, "COST_ESTIMATE") and r["unit"] in UNIT_CR:
            f = UNIT_CR[r["unit"]]   # tolerance: Rs 1 or half the last printed digit, whichever is larger
            docs[(r["source_role"], r["key_struct"])].append((v * f, max(tol0, 0.5 * 10 ** -_printed_decimals(r) * f), r))
    n = 0
    for (role, comp), rows in sorted(docs.items()):
        if comp not in est:
            continue
        key, name = f"cost:{comp}@{role}", comp.replace("_", " ")
        n += 1
        if any(k == comp and m > 1 for (k, _), m in per_sheet.items()):
            yield not_verifiable(f"the estimate has more than one recap line for {name}; not compared", key=key)
        else:
            yield from _component_outcomes(role, name, key, rows, est[comp])
    return n


def _component_outcomes(role, name, key, rows, ref):
    bad = defaultdict(list)
    for v, tol, r in rows:
        if not any(abs(v - b) <= tol + 1e-9 for b, _ in ref):
            bad[r["value"]].append((v, r))
    if not bad:
        yield passed(key=key, evidence=[(r["id"], "A") for _, _, r in rows][:10] + [(ref[0][1]["id"], "B")])
        return
    req = "COST_ESTIMATE: " + ", ".join(sorted({f"{_fmt(rb['value'])} INR ({_where(rb)})" for _, rb in ref}))
    for val, hits in sorted(bad.items()):
        closest = min(ref, key=lambda x: abs(x[0] - hits[0][0]))
        where = ", ".join(sorted({_where(r) for _, r in hits}))
        unit = hits[0][1]["unit"]
        yield finding(f"Cost of {name} {val} {unit} in {role} ({where}) differs from the estimate",
                      observed=f"{role}: {val} {unit} ({where})", required=req, key=key,
                      evidence=[(r["id"], "A") for _, r in hits] + [(closest[1]["id"], "B")])


def c07_cost_breakup(ctx):
    n = yield from _components(ctx)
    if not n:
        raise NotVerifiable("no cost component stated in both a report and the estimate")


def matrix(c, run_id):
    """{"<attr>:<identity>": {"label", "documents": {role: [{"value", "unit", "where", "fact_id"}]}}} for C07/C08/C36."""
    from samanvay.rules.engine import Ctx
    ctx = Ctx(c, run_id, {"params": {}}, {})
    out = {}
    for attr, ident, label, sources, _ in C07_PARAMS + C08_PARAMS + C36_PARAMS:
        docs = {role: [{"value": v, "unit": r["unit"], "where": _where(r), "fact_id": r["id"]} for v, r in rows]
                for role, rows in sorted(_gather(ctx, sources).items())}
        out[f"{attr}:{ident}"] = {"label": label, "documents": docs}
    return out


# ---------- estimate line counts ----------
def _estimate_lines(ctx):
    rows = defaultdict(dict)
    for f in ctx.facts("boq_item", role="COST_ESTIMATE"):
        rows[f["key_struct"]][f["attribute"]] = f
    return [r for r in rows.values() if "description" in r]


def _count_lines(lines, rx, exclude=None):
    """(total count, evidence facts) of estimate lines whose description matches rx and whose unit is a count."""
    total, ev = 0.0, []
    for r in lines:
        d = str(r["description"]["value"] or "")
        if not re.search(rx, d, re.I) or (exclude and exclude.search(d)):
            continue
        q = num(r["qty"]) if "qty" in r else None
        if q is None or "unit" not in r or not COUNT_UNIT.match(str(r["unit"]["value"] or "")):
            continue
        total += q
        ev += [r["qty"]["id"], r["description"]["id"]]
    return total, ev


def _ch(m):
    return f"{m // 1000}+{m % 1000:03d}"


def _gap(x, y):
    """Distance between two items (chainage, ..., optional (from, to) range as last element when len 3)."""
    (a0, a1), (b0, b1) = (x[2] if len(x) > 2 else (x[0], x[0])), (y[2] if len(y) > 2 else (y[0], y[0]))
    return max(0, b0 - a1, a0 - b1)


def _match_lists(a, b, tol):
    """Unmatched items of two [(chainage, payload[, (from, to)])] lists, greedy nearest within tol."""
    left, right = list(a), list(b)
    for x in list(left):
        near = [y for y in right if _gap(x, y) <= tol]
        if near:
            right.remove(min(near, key=lambda y: _gap(x, y)))
            left.remove(x)
    return left, right


# ---------- C19 facilities ----------
CH = re.compile(r"\b(\d{1,3})\s*\+\s*(\d{3})\b")


def _facilities(ctx, role):
    """{type: [(chainage_m, count, type_fact, (from_m, to_m))]} of a schedule (range from the row text if given)."""
    rows = defaultdict(dict)
    for f in ctx.facts("facility", role=role):  # one row = same key and same source line
        rows[(f["key_struct"] or f["id"], f["text"])][f["attribute"]] = f
    out = defaultdict(list)
    for r in rows.values():
        if "type" not in r:
            continue
        t = str(r["type"]["value"]).lower().replace("truck_lay_bye", "truck_layby")
        n = num(r["count"]) if "count" in r else None
        if n is None:
            n = 2 if "side" in r and str(r["side"]["value"]).strip().lower() in ("bhs", "both") else 1
        ch = r["type"]["key_chainage_m"]
        chs = [int(a) * 1000 + int(b) for a, b in CH.findall(r["type"]["text"] or "")]
        rng = (min(chs), max(chs)) if len(chs) >= 2 and ch in chs else (ch, ch)
        out[t].append((ch, n, r["type"], rng))
    return out


def c19_facilities(ctx):
    tol = ctx.param("match_tol_m")
    sch = {role: _facilities(ctx, role) for role in ("SCHEDULE_B", "SCHEDULE_C")}
    if not any(sch.values()):
        raise NotVerifiable("missing input: facility.type (SCHEDULE_B, SCHEDULE_C)")
    # 1. Sch B vs Sch C by type and chainage (only when both schedules list facilities)
    if sch["SCHEDULE_B"] and sch["SCHEDULE_C"]:
        for t in FACILITY_RX:  # a type listed in only one schedule is that schedule's business (SP:84 App. 2)
            b = [(ch, f, rng) for ch, _, f, rng in sch["SCHEDULE_B"].get(t, []) if ch is not None]
            cc = [(ch, f, rng) for ch, _, f, rng in sch["SCHEDULE_C"].get(t, []) if ch is not None]
            if not (b and cc):
                continue
            only_b, only_c = _match_lists(b, cc, tol)
            for (ch, f, _), here, there in [(x, "SCHEDULE_B", "SCHEDULE_C") for x in only_b] + \
                                        [(x, "SCHEDULE_C", "SCHEDULE_B") for x in only_c]:
                yield finding(f"{t.replace('_', ' ')} at {_ch(ch)} in {here} is not in {there}",
                              observed=f"{here}: {t} at {_ch(ch)}", required=f"same {t} listed in {there}",
                              key=f"facility:{t}@{ch}", chainage_m=ch, evidence=[(f["id"], "A")])
            ctx.examined += len(b) + len(cc)
    else:
        yield not_verifiable("only one schedule lists facilities; chainage match skipped",
                             key="facility:schedule_match")
    # 2. counts: schedules vs estimate
    lines = _estimate_lines(ctx)
    for t, rx in FACILITY_RX.items():
        src = "SCHEDULE_C" if sch["SCHEDULE_C"].get(t) else "SCHEDULE_B"
        items = sch[src].get(t, [])
        if not items:
            continue
        n_sch = sum(x[1] for x in items)
        key = f"facility:{t}@COST_ESTIMATE"
        if not lines:
            yield not_verifiable("missing input: boq_item (COST_ESTIMATE)", key=key); continue
        n_est, ev = _count_lines(lines, rx)
        if not ev:
            yield not_verifiable(f"no estimate line counted in Nos for {t}", key=key); continue
        sch_ev = [(x[2]["id"], "B") for x in items]
        if abs(n_est - n_sch) > 1e-9:
            yield finding(f"{src} lists {_fmt(n_sch)} {t.replace('_', ' ')}(s); the estimate provides {_fmt(n_est)}",
                          observed=f"estimate: {_fmt(n_est)} Nos", required=f"{src}: {_fmt(n_sch)} Nos", key=key,
                          evidence=[(i, "A") for i in ev] + sch_ev)
        else:
            yield passed(key=key, evidence=[(i, "A") for i in ev] + sch_ev)


# ---------- C20 junctions ----------
def _junctions(ctx, role):
    return [(f["key_chainage_m"], f) for f in ctx.facts("junction", "chainage_m", role)
            if f["key_chainage_m"] is not None]


def c20_junctions(ctx):
    tol = ctx.param("match_tol_m")
    b = _junctions(ctx, "SCHEDULE_B")
    if not b:
        raise NotVerifiable("missing input: junction.chainage_m (SCHEDULE_B)")
    types = {f["key_chainage_m"]: f for f in ctx.facts("junction", "type", "SCHEDULE_B")}
    # 1. Sch B vs any other document that lists junctions by chainage (P&P drawings when extracted)
    others = sorted({f["source_role"] for f in ctx.facts("junction", "chainage_m")} - {"SCHEDULE_B", None})
    for role in others:
        o = _junctions(ctx, role)
        only_b, only_o = _match_lists(b, o, tol)
        for (ch, f), here, there in [(x, "SCHEDULE_B", role) for x in only_b] + \
                                    [(x, role, "SCHEDULE_B") for x in only_o]:
            ev = [(f["id"], "A")] + ([(types[ch]["id"], "A")] if ch in types and here == "SCHEDULE_B" else [])
            yield finding(f"Junction at {_ch(ch)} in {here} is not in {there}", observed=f"{here}: junction at {_ch(ch)}",
                          required=f"junction listed in {there} within {tol} m", key=f"junction:{here}@{ch}",
                          chainage_m=ch, evidence=ev)
        ctx.examined += len(b) + len(o)
    # 2. count vs the estimate
    lines = _estimate_lines(ctx)
    n_est, ev = _count_lines(lines, JUNCTION_RX.pattern, JUNCTION_NOT)
    key = "junction:count@COST_ESTIMATE"
    b_ev = [(f["id"], "B") for _, f in b]
    if not lines:
        yield not_verifiable("missing input: boq_item (COST_ESTIMATE)", key=key)
    elif not ev:
        yield not_verifiable("no estimate line counted in Nos for junctions", key=key)
    elif abs(n_est - len(b)) > 1e-9:
        yield finding(f"SCHEDULE_B lists {len(b)} junctions; the estimate provides {_fmt(n_est)}",
                      observed=f"estimate: {_fmt(n_est)} Nos", required=f"SCHEDULE_B: {len(b)} junctions", key=key,
                      evidence=[(i, "A") for i in ev] + b_ev)
    else:
        yield passed(key=key, evidence=[(i, "A") for i in ev] + b_ev)
    if not others:
        yield not_verifiable("no P&P junction facts; Sch B vs P&P match skipped", key="junction:plan_profile")


# ---------- C08-EXIST existing lane configuration vs existing carriageway (Schedule A) ----------
# Whitelists: only these whole-cell forms are read (after lower case, hyphens/brackets -> spaces); anything else abstains.
LANE_N = {"single": 1, "one": 1, "1": 1, "intermediate": 1, "two": 2, "2": 2, "double": 2, "four": 4, "4": 4,
          "six": 6, "6": 6, "eight": 8, "8": 8}
_EXTRA = r"(?: ?(?:\+|&|with|without|and) ?(?:ps|paved shoulders?|hard shoulders?|earthen shoulders?|service roads?|sr))*"
LANE_FORM = re.compile(rf"(?:(?P<pre>divided|undivided) )?(?P<n>{'|'.join(LANE_N)}) ?(?:lanes?|l)"
                       rf"(?: (?P<post>divided|undivided)(?: carriageway)?)?{_EXTRA}")
LANE_WORDS = {"dual carriageway": "dual", "divided carriageway": "dual", "twin carriageway": "dual",
              "single carriageway": "single", "undivided carriageway": "single"}
CW_SIDE = re.compile(r"(?i)\beach\b|both\s*sides?|either\s*side|per\s*side|\b[lr]hs\b|\bleft\b|\bright\b")
_W = r"(\d+(?:\.\d+)?)(?: ?m)?"
CW_FORMS = [(re.compile(_W), 1), (re.compile(rf"{_W} ?(?:\+|&|and) ?{_W}"), 2), (re.compile(rf"2 ?[x×] ?{_W}"), 2)]
CW_WORDS = {"single": "single", "single carriageway": "single", "dual": "dual", "dual carriageway": "dual"}


def _norm_cell(text):
    return re.sub(r"\s+", " ", re.sub(r"[-–—()]", " ", str(text or "").lower())).strip(" .,")


def _lane_arrangement(text):
    """'single' / 'dual' carriageway implied by a whitelisted lane configuration text, else None.
    One lane count: <= 2 single (abstain if also 'divided'), >= 4 dual (single if 'undivided')."""
    t = _norm_cell(text)
    if t in LANE_WORDS:
        return LANE_WORDS[t]
    m = LANE_FORM.fullmatch(t)
    if not m:
        return None
    n, div = LANE_N[m["n"]], m["pre"] or m["post"]
    if n >= 4:
        return None if div == "undivided" else "dual"   # a 4-lane undivided road may be printed as two halves
    return None if div == "divided" else "single"


def _cw_arrangement(text, min_w):
    """('single' | 'dual' | None, widths) of a whitelisted carriageway cell: one width (single); 'a + a', 'a & a',
    'a and a', '2 x a' with equal carriageway-sized widths (dual); the words single / dual. Else None."""
    t = _norm_cell(text)
    if t in CW_WORDS:
        return CW_WORDS[t], []
    for rx, n in CW_FORMS:
        m = rx.fullmatch(t)
        if m:
            ws = [float(x) for x in m.groups()] * (2 if len(m.groups()) == 1 and n == 2 else 1)
            if min(ws) < min_w or len(set(ws)) > 1:
                return None, ws         # lane-sized widths, or two different widths (range / alternatives)
            return ("single" if n == 1 else "dual"), ws
    return None, []


def _sch_a_rows(ctx, entity):
    g = defaultdict(dict)
    for f in ctx.facts(entity, None, "SCHEDULE_A"):
        g[f["extract_id"]].setdefault(f["attribute"], f)
    return [r for r in g.values() if num(r.get("from_m")) is not None and num(r.get("to_m")) is not None]


def c08_existing_lanes(ctx):
    min_ov, min_w = ctx.param("min_overlap_m"), ctx.param("min_carriageway_m")
    stretches = [r for r in _sch_a_rows(ctx, "existing_stretch") if "lanes" in r]
    if not stretches:
        raise NotVerifiable("missing input: existing_stretch.lanes with a chainage range (SCHEDULE_A)")
    cws = [r for r in _sch_a_rows(ctx, "existing_carriageway") if "carriageway_text" in r]
    if not cws:
        raise NotVerifiable("missing input: existing_carriageway.carriageway_text with a chainage range (SCHEDULE_A)")

    def system(r):
        return str(r["ch_system"]["value"]) if "ch_system" in r else "existing"

    for s in sorted(stretches, key=lambda r: num(r["from_m"])):
        a, b = sorted((num(s["from_m"]), num(s["to_m"])))
        lane = s["lanes"]
        key = f"lanes:existing@{round(a)}"
        span = f"{_ch(round(a))}-{_ch(round(b))}"
        ch = lane["key_chainage_m"]
        exp = _lane_arrangement(lane["value"])
        if exp is None:
            yield not_verifiable(f"lane configuration '{lane['value']}' not recognised as a single or dual carriageway",
                                 key=key, chainage_m=ch, evidence=[lane["id"]])
            continue
        over = []
        for r in cws:
            c0, c1 = sorted((num(r["from_m"]), num(r["to_m"])))
            if r["carriageway_text"]["doc_id"] == lane["doc_id"] and system(r) == system(s) \
                    and min(b, c1) - max(a, c0) > min_ov:
                over.append(r)
        if not over:
            yield not_verifiable(f"no carriageway row of the same schedule overlaps {span} by more than {min_ov} m",
                                 key=key, chainage_m=ch, evidence=[lane["id"]])
            continue
        bad, unread = [], []
        for r in over:
            got, ws = _cw_arrangement(r["carriageway_text"]["value"], min_w)
            if got is None or (exp == "dual" and got == "single" and ws):
                unread.append(r)        # unreadable; a lone width over a dual stretch may be one carriageway's width
            elif got != exp:
                bad.append(r)
        ev = [(lane["id"], "A")] + [(r["carriageway_text"]["id"], "B") for r in bad or over]
        if bad:
            cw_txt = "; ".join(f"{_ch(round(num(r['from_m'])))}-{_ch(round(num(r['to_m'])))}: "
                               f"'{r['carriageway_text']['value']}'" for r in bad)
            yield finding(f"Schedule A gives {span} as '{lane['value']}' ({exp} carriageway) but its carriageway table "
                          f"gives a {'dual' if exp == 'single' else 'single'} carriageway over that stretch",
                          observed=f"carriageway table: {cw_txt}", required=f"{exp} carriageway ('{lane['value']}')",
                          key=key, chainage_m=ch, evidence=ev)
        elif unread:
            yield not_verifiable(f"carriageway width text over {span} not read as a single or dual carriageway: "
                                 + "; ".join(f"'{r['carriageway_text']['value']}'" for r in unread),
                                 key=key, chainage_m=ch, evidence=ev)
        else:
            yield passed(key=key, chainage_m=ch, evidence=ev)
