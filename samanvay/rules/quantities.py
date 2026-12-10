"""Quantity re-derivation (T-48, C27): bituminous layer quantities from TCS widths x TCS lengths x crust thickness
vs the estimate line, with the difference priced at the estimate rate.

Per TCS type: width = carriageways (2 when the sheet shows a median) x (carriageway + paved shoulder) from the TCS
drawing (only values read twice on the sheet), length = TCS schedule row lengths of that type. Thickness = the one
value the pavement report (else main report, else verified TCS crust) states. Any missing or ambiguous input ->
NOT_VERIFIABLE (abstain rather than guess the mapping). Mapping table: rules/ruleset.toml C27 `layer_map`.
"""
import re
from collections import defaultdict

from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, num, passed

VOLUME = re.compile(r"(?i)^\s*(cum|cu\.?\s*m\.?|m3|m³|cubic\s*met(?:re|er)s?)\s*$")
AREA = re.compile(r"(?i)^\s*(sqm|sq\.?\s*m\.?|m2|m²|square\s*met(?:re|er)s?)\s*$")


def _tcs(s):
    return re.sub(r"\s+", "", str(s or "")).upper()


def _ok(r):
    return r["agreement"] is None or r["agreement"] >= 1


def _sections(ctx):
    """[(tcs id, length_m, width_m, [fact ids])] or raises NotVerifiable."""
    lengths = {}
    for att in ("total_length_m", "rows_length_m"):  # computed row sum wins over the printed summary
        for r in ctx.facts("tcs_type", att, "TCS_SCHEDULE"):
            if num(r) is not None:
                lengths[_tcs(r["key_struct"])] = (num(r), r["id"])
    if not lengths:
        raise NotVerifiable("missing input: TCS lengths (tcs_type.rows_length_m, TCS_SCHEDULE)")
    dw = defaultdict(lambda: defaultdict(list))
    for r in ctx.facts("tcs_type", role="TCS_DRAWINGS"):
        dw[_tcs(r["key_struct"])][r["attribute"]].append(r)
    out, missing = [], []
    for t, (length, lid) in sorted(lengths.items()):
        if length <= 0:
            continue
        a = dw.get(t, {})
        cw = [r for r in a.get("carriageway_m", []) if _ok(r)]
        ps = [r for r in a.get("paved_shoulder_m", []) if _ok(r)]
        if len({num(r) for r in cw}) != 1 or len({num(r) for r in ps}) != 1:
            missing.append(t)
            continue
        n = 2 if a.get("median_m") or a.get("separator_m") else 1
        out.append((t, length, n * (num(cw[0]) + num(ps[0])), [lid, cw[0]["id"], ps[0]["id"]], n))
    if missing:
        raise NotVerifiable(f"no verified carriageway / paved shoulder width on the TCS drawing for {', '.join(missing)}")
    return out


def _thickness(ctx, layer):
    """(mm, [fact ids], confirmed by a second document?) or (None, reason)."""
    found = {}
    for role in ("PAVEMENT_REPORT", "MAIN_REPORT", "TCS_DRAWINGS"):
        rows = [r for r in ctx.facts("param" if role != "TCS_DRAWINGS" else "tcs_type", f"crust_{layer}_mm", role)
                if num(r) and _ok(r)]
        if rows:
            found[role] = rows
    if not found:
        return None, f"no {layer.upper()} thickness stated"
    role, rows = next(iter(found.items()))
    vals = {num(r) for r in rows}
    if len(vals) > 1:
        return None, f"{role} states several {layer.upper()} thicknesses ({', '.join(f'{v:g}' for v in sorted(vals))} mm)"
    mm = vals.pop()
    confirmed = any(num(r) == mm for rr in list(found.values())[1:] for r in rr)
    return (mm, [rows[0]["id"]], confirmed), None


def _lines(ctx, rx, excl):
    rows = defaultdict(dict)
    for f in ctx.facts("boq_item", role="COST_ESTIMATE"):
        rows[f["key_struct"]][f["attribute"]] = f
    return [r for k, r in sorted(rows.items()) if "description" in r and re.search(rx, str(r["description"]["value"]))
            and not re.search(excl, str(r["description"]["value"])) and not re.search(excl, k.split("!")[0])]


def c27_quantity_rederivation(ctx):
    tol, excl = ctx.param("qty_tol_pct"), ctx.param("exclude_rx")
    if not ctx.facts("boq_item", "description", "COST_ESTIMATE"):
        raise NotVerifiable("missing input: boq_item (COST_ESTIMATE)")
    secs = _sections(ctx)
    area = sum(length * width for _, length, width, _, _ in secs)
    trace = " + ".join(f"{t}: {n} x {width / n:g} m x {length:,.0f} m" for t, length, width, _, n in secs)
    sec_ev = [(i, "tcs") for s in secs for i in s[3]]
    for m in ctx.param("layer_map"):
        layer, key = m["layer"], f"quantity:{m['layer']}"
        lines = _lines(ctx, m["rx"], excl)
        if not lines:
            continue
        if len(lines) > 1:
            yield not_verifiable(f"{len(lines)} main-carriageway estimate lines match {layer.upper()} "
                                 f"({', '.join(r['description']['key_struct'] for r in lines)}); mapping ambiguous",
                                 key=key, evidence=[r["description"]["id"] for r in lines]); continue
        r = lines[0]
        unit = str(r["unit"]["value"]) if "unit" in r else ""
        qty = num(r["qty"]) if "qty" in r else None
        if qty is None or not (VOLUME.match(unit) or AREA.match(unit)):
            yield not_verifiable(f"estimate line {r['description']['key_struct']} has no quantity in cum or sqm",
                                 key=key, evidence=[r["description"]["id"]]); continue
        th, why = _thickness(ctx, layer)
        if th is None:
            yield not_verifiable(why, key=key, evidence=[r["qty"]["id"]]); continue
        mm, th_ev, confirmed = th
        vol = VOLUME.match(unit)
        want = area * mm / 1000 if vol else area
        u = "cum" if vol else "sqm"
        ev = [(r["qty"]["id"], "estimate")] + sec_ev + ([(i, "tcs") for i in th_ev] if vol else [])
        ctx.examined += 1
        diff = qty - want
        if abs(diff) <= abs(want) * tol / 100:
            yield passed(key=key, evidence=ev); continue
        rate = num(r["amount"]) / qty if "amount" in r and num(r["amount"]) and qty else (num(r["rate"]) if "rate" in r else None)
        rs = f"; Rs {diff * rate:+,.0f} at the estimate rate" if rate else ""
        how = f"({trace}){f' x {mm:g} mm' if vol else ''}"
        yield finding(f"Estimate {layer.upper()} quantity at {r['description']['key_struct']} differs from the TCS "
                      f"re-derivation by {diff / want * 100:+.1f}%{rs}", observed=f"{qty:,.1f} {u}",
                      required=f"{want:,.1f} {u} = {how}, within {tol:g}%", key=key, evidence=ev,
                      severity=ctx.params.get("high_confidence_severity") if confirmed else None)
