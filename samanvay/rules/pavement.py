"""Pavement rules (T-26): C25 pavement chain (design traffic, design period, crust agree across documents) and
C26 pavement design inputs vs IRC:37 / MoRTH limits. Thresholds only from register rows; the IRC:37 design-traffic
and resilient-modulus equations are not recomputed here.

Drawing values read only once on the sheet (agreement 0, companion tcs_type.not_verifiable) are never compared:
they give one NOT_VERIFIABLE outcome per attribute instead. Exception (C25 crust): a layer thickness read once on a
sheet (single_token) takes the pavement report's value of that layer and pavement type as its second reading, only when
the report states exactly one value for it; equal -> verified: compared with a schedule value when one exists, else a PASS
worded as "read once, confirmed by the pavement report" (not an independent check); unequal, or several report values ->
still NOT_VERIFIABLE, naming the readings (never a finding).
"""
import re
from collections import defaultdict

from samanvay.rules.consistency import EXISTING, _fmt, _where
from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, num, passed

LAYERS = ("bc", "sdbc", "bm", "dbm", "wmm", "gsb", "pqc", "dlc", "subgrade")
# reference first: the schedules bind the concessionaire, then the design report, then the rest
ORDER = ["SCHEDULE_D", "SCHEDULE_B", "PAVEMENT_REPORT", "MAIN_REPORT", "TCS_DRAWINGS", "TRAFFIC_REPORT", "PATSC_PPT",
         "COST_ESTIMATE"]


def _rank(group):
    role = group.split("/")[0]
    return (ORDER.index(role) if role in ORDER else len(ORDER), group)


def _gather(ctx, entity, attribute):
    """({group: [(value, row)]}, [unverified drawing rows]); group = role, or role/TCS id for drawing facts."""
    out, weak = defaultdict(list), []
    for r in ctx.facts(entity, attribute):
        v = num(r)
        if v is None or not r["source_role"] or EXISTING.search(r["text"] or ""):
            continue
        if r["agreement"] is not None and r["agreement"] < 1:
            weak.append(r)
            continue
        g = r["source_role"] + (f"/{r['key_struct']}" if entity == "tcs_type" and r["key_struct"] else "")
        out[g].append((v, r))
    return out, weak


def _compare(ctx, ident, label, unit, by_group, tol):
    """Each group vs the first group in ORDER; a group agrees when any of its values matches any reference value."""
    groups = sorted(by_group, key=_rank)
    ref_g, ref = groups[0], by_group[groups[0]]
    ref_txt = ", ".join(sorted({f"{_fmt(v, unit)} ({_where(r)})" for v, r in ref}))
    for g in groups[1:]:
        mine, key = by_group[g], f"pavement_chain:{ident}@{g}"
        if any(abs(a - b) <= tol(b) + 1e-9 for a, _ in mine for b, _ in ref):
            yield passed(key=key, evidence=[(r["id"], "A") for _, r in mine])
            continue
        obs = ", ".join(sorted({f"{_fmt(v, unit)} ({_where(r)})" for v, r in mine}))
        yield finding(f"{label} in {g} differs from {ref_g}", observed=f"{g}: {obs}", required=f"{ref_g}: {ref_txt}",
                      key=key, evidence=[(r["id"], "A") for _, r in mine] + [(r["id"], "B") for _, r in ref])


FLEX_LAYERS, RIGID_LAYERS = {"bc", "sdbc", "bm", "dbm", "wmm"}, {"pqc", "dlc"}


def _ptype(layers):
    """'flexible' / 'rigid' from the typed layers of one stack, None when both or neither."""
    t = {"flexible" if k in FLEX_LAYERS else "rigid" for k in layers if k in FLEX_LAYERS | RIGID_LAYERS}
    return t.pop() if len(t) == 1 else None


def _second_readings(ctx):
    """{drawing fact id: [(report value, report row)]} for crust facts read once on their sheet: the pavement report's
    values of the same layer and pavement type (GSB / subgrade take the type of the sheet's and the report's stack)."""
    single = {(r["doc_id"], r["page"], r["key_struct"], str(r["value"]).partition(":")[0])
              for r in ctx.facts("tcs_type", "not_verifiable", "TCS_DRAWINGS")
              if str(r["value"]).partition(":")[2] == "single_token"}
    if not single:
        return {}
    rows = {k: [r for r in ctx.facts(None, f"crust_{k}_mm") if num(r) is not None] for k in LAYERS}
    sheet, report = defaultdict(set), defaultdict(set)
    for k, rs in rows.items():
        for r in rs:
            if r["source_role"] == "TCS_DRAWINGS":
                sheet[(r["doc_id"], r["page"], r["key_struct"])].add(k)
            elif r["source_role"] == "PAVEMENT_REPORT":
                report[r["doc_id"]].add(k)
    out = {}
    for k, rs in rows.items():
        # every report mention counts towards "one distinct value"; at least one of them must be a verified reading
        rep = [p for p in rs if p["source_role"] == "PAVEMENT_REPORT" and p["entity"] == "param"
               and not EXISTING.search(p["text"] or "")]
        for r in rs:
            if r["source_role"] != "TCS_DRAWINGS" or (r["doc_id"], r["page"], r["key_struct"], r["attribute"]) not in single:
                continue
            t = _ptype({k}) or _ptype(sheet[(r["doc_id"], r["page"], r["key_struct"])])
            mine = [p for p in rep if t is not None and (_ptype({k}) or _ptype(report[p["doc_id"]])) == t]
            ok = any(p["agreement"] is None or p["agreement"] >= 1 for p in mine)
            out[r["id"]] = [(num(p), p) for p in mine] if ok else []
    return out


def c25_pavement_chain(ctx):
    msa_tol, mm_tol = ctx.params.get("msa_tol_pct", 0) / 100, ctx.param("thickness_tol_mm")
    specs = [("design_msa", "design traffic", "msa", [("param", "design_msa")], lambda b: abs(b) * msa_tol),
             ("design_period", "pavement design period", "years", [("param", "design_period_years")], lambda b: 0)]
    specs += [(f"crust_{k}", f"{k.upper()} thickness", "mm", [("param", f"crust_{k}_mm"), ("tcs_type", f"crust_{k}_mm")],
               lambda b: mm_tol) for k in LAYERS]
    compared, second = 0, _second_readings(ctx)
    for ident, label, unit, sources, tol in specs:
        by_group, weak, differ, confirmed = defaultdict(list), [], [], defaultdict(list)
        for ent, att in sources:
            g, w = _gather(ctx, ent, att)
            for k, v in g.items():
                by_group[k] += v
            for r in w:
                rep = second.get(r["id"], [])
                vals = {v for v, _ in rep}
                if len(vals) == 1 and abs(num(r) - next(iter(vals))) < 1e-9:   # report value = second reading
                    confirmed[f"TCS_DRAWINGS/{r['key_struct']}" if r["key_struct"] else "TCS_DRAWINGS"].append((num(r), r))
                    continue
                weak.append(r)
                rtxt = ", ".join(sorted({f"{_fmt(v, unit)} ({_where(p)})" for v, p in rep}))
                if len(vals) > 1:
                    differ.append(f"{r['key_struct'] or 'drawing'} ({_where(r)}) {_fmt(num(r), unit)}: the pavement report "
                                  f"states several values ({rtxt}), so it cannot confirm one")
                elif rep:
                    differ.append(f"{r['key_struct'] or 'drawing'} ({_where(r)}) {_fmt(num(r), unit)} vs pavement report {rtxt}")
        if weak:
            why = f"; {'; '.join(differ)}" if differ else ""
            yield not_verifiable(f"{label} on {len(weak)} drawing sheet(s) not verified (read once on the sheet, or "
                                 f"disagreeing copies); not compared{why}",
                                 key=f"pavement_chain:{ident}@TCS_DRAWINGS",
                                 evidence=[r["id"] for r in weak] + [p["id"] for r in weak for _, p in second.get(r["id"], [])])
        if confirmed:
            ref = min(set(by_group) | set(confirmed), key=_rank).split("/")[0]
            if ref == "PAVEMENT_REPORT":   # the report is both the second reading and the reference: not independent
                compared += 1
                for g, mine in sorted(confirmed.items()):
                    rep = {p["id"]: (v, p) for _, r in mine for v, p in second[r["id"]]}.values()
                    yield passed(f"{label} {_fmt(mine[0][0], unit)} in {g}: read once on the drawing, confirmed by the "
                                 f"pavement report ({', '.join(sorted({_where(p) for _, p in rep}))}); no schedule states "
                                 f"this layer, so this is not an independent drawing-vs-report check",
                                 key=f"pavement_chain:{ident}@{g}",
                                 evidence=[(r["id"], "A") for _, r in mine] + [(p["id"], "B") for _, p in rep])
            else:                          # a schedule is the reference: the confirmed value is compared with it
                for g, mine in confirmed.items():
                    by_group[g] += mine
        if len(by_group) < 2:
            continue
        compared += 1
        yield from _compare(ctx, ident, label.capitalize(), unit, by_group, tol)
    if not compared:
        raise NotVerifiable("no pavement parameter (msa, design period, crust) is stated in two or more documents")


# ---------- C26 ----------
DIVIDED = re.compile(r"(?i)(?<!un)divided|dual\s+carriageway")
LDF_BY_LANES = {4: "ldf_dual_two_lane", 6: "ldf_dual_three_lane", 8: "ldf_dual_four_lane"}


def _by_role(rows):
    out = defaultdict(list)
    for r in rows:
        v = num(r)
        if v is not None and r["source_role"] and not EXISTING.search(r["text"] or ""):
            if r["agreement"] is None or r["agreement"] >= 1:
                out[r["source_role"]].append((v, r))
    return out


def _cid(ctx, name):
    """Register row behind a resolved param (cited rows of this rule hold distinct values)."""
    v = ctx.params.get(name)
    return next((c for c in ctx.rule["clause_ids"] if num(ctx.register[c]["value"]) == v), None)


def _limit(ctx, ident, label, rows, bad, required, clause, unit="%"):
    """One outcome per document: FINDING with every offending mention, else PASS."""
    for role, vals in sorted(_by_role(rows).items()):
        off = [(v, r) for v, r in vals if bad(v)]
        key = f"pavement_input:{ident}@{role}"
        if not off:
            yield passed(key=key, evidence=[r["id"] for _, r in vals], clauses=[clause] if clause else None)
            continue
        obs = ", ".join(sorted({f"{_fmt(v, unit)} ({_where(r)})" for v, r in off}))
        yield finding(f"{label} in {role} is outside the code limit", observed=obs, required=required, key=key,
                      evidence=[r["id"] for _, r in off], clauses=[clause] if clause else None)


def _lanes(ctx):
    """(lanes, divided?) of the proposal from param.lanes (most common) and lane/TCS description text."""
    rows = [r for r in ctx.facts("param", "lanes") if num(r) and not EXISTING.search(r["text"] or "")]
    if not rows:
        return None, False
    counts = defaultdict(int)
    for r in rows:
        counts[int(num(r))] += 1
    texts = [r["text"] or "" for r in rows] + [str(r["value"]) for r in ctx.facts("tcs_type", "description")]
    return max(counts, key=counts.get), any(DIVIDED.search(t) for t in texts)


RIGID = re.compile(r"(?i)\brigid\b|IRC\s*[:-]?\s*58\b|\bconcrete\s+pavement|\bPQC\b")
FLEXIBLE = re.compile(r"(?i)\bflexible\b|\bbituminous\b|IRC\s*[:-]?\s*37\b")


def _rigid_only(ctx, r):
    """The fact's line or page speaks of a rigid (IRC:58) pavement and never of a flexible (IRC:37) one."""
    page = ctx.c.execute("SELECT f.value FROM fact f JOIN extract e ON e.id=f.extract_id WHERE e.doc_id=? AND e.page=?"
                         " AND f.entity='page' AND f.attribute='text'", (r["doc_id"], r["page"])).fetchone()
    t = f"{r['text'] or ''}\n{page[0] if page else ''}"
    return bool(RIGID.search(t)) and not FLEXIBLE.search(t)


def c26_pavement_inputs(ctx):
    cbr = ctx.facts("param", "design_cbr_pct") + ctx.facts("tcs_type", "subgrade_cbr_pct")
    examined = 0
    if cbr:
        examined += 1
        cap = ctx.param("cbr_cap_pct")
        yield from _limit(ctx, "design_cbr", "Design subgrade CBR", cbr, lambda v: v > cap, f"<= {_fmt(cap)} %",
                          _cid(ctx, "cbr_cap_pct"))
        lo = ctx.param("effective_cbr_min_pct")
        low = [r for r in cbr if (num(r) or lo + 1) <= lo]
        if low:  # IRC:37 6.4.3 applies above 450 CVPD; commercial traffic of the construction year is not extracted
            yield not_verifiable(f"effective CBR {', '.join(sorted({_fmt(num(r)) for r in low}))} % is not above "
                                 f"{_fmt(lo)} %; the minimum applies above 450 CVPD (commercial traffic not extracted)",
                                 key="pavement_input:effective_cbr", evidence=[r["id"] for r in low])
    # the IRC:37 design period is for flexible pavement; skip mentions on pages that design a rigid pavement only
    per = [r for r in ctx.facts("param", "design_period_years") if not _rigid_only(ctx, r)]
    if per:
        examined += 1
        need = ctx.param("design_period_nh_years")
        yield from _limit(ctx, "design_period", "Pavement design period", per, lambda v: v < need,
                          f">= {_fmt(need)} years (National Highway)", _cid(ctx, "design_period_nh_years"),
                          unit="years")
    ldf = ctx.facts("param", "ldf")
    if ldf:
        examined += 1
        lanes, divided = _lanes(ctx)
        name = LDF_BY_LANES.get(lanes)
        if name is None or not divided:
            yield not_verifiable(f"carriageway configuration not established ({lanes or '?'} lanes, divided: {divided}); "
                                 "LDF not checked", key="pavement_input:ldf", evidence=[r["id"] for r in ldf])
        else:
            want = ctx.param(name)
            yield from _limit(ctx, "ldf", f"Lane distribution factor ({lanes}-lane divided)", ldf,
                              lambda v: abs(v - want) > 1e-9, f"{_fmt(want)} ({lanes}-lane divided)",
                              _cid(ctx, name), unit=None)
    yield not_verifiable("the CBR percentile adopted is not extracted; check it is the 90th percentile",
                         key="pavement_input:cbr_percentile")
    if not examined:
        raise NotVerifiable("missing input: param.design_cbr_pct / design_period_years / ldf")
