"""Curve report reader (T-14): horizontal curves, PVIs / vertical curves and gradients from the curve workbook.

Header detection: a row with a Radius column is a horizontal table; a row with Grade In / Grade Out is a vertical
table. Visible sheets are used; hidden sheets only when no visible sheet has that table (hidden copies are
working data and would duplicate every curve). Values come from constants or cached formula values; a formula
cell without a cached value is never used: it becomes a fact with value NULL, confidence 0 and the reason in
`text` ("uncached formula: ..."). A curve row whose radius is such a formula is not read further; it also gets one
coverage fact curve.not_verifiable = 'row:<reason>' so the curve rules abstain once for the row, not once per rule.

Units: strings like "800.000m", "100 km/h", "12+600.00m" are parsed; superelevation <= 0.15 is read as a fraction
(x100); a grade column whose values are all within +-0.2 and whose header has no "%" is read as fractions (x100).
"""
import argparse, re, sys

from samanvay import db
from samanvay.extract.estimate import _at, _find, cell_name, chainage_m, formula_text, is_num, read_sheets

ROLES = {"CURVE_REPORT"}
EXTRACTOR = "curves"

FACTS = {
    "curve.radius_m": "horizontal curve radius, m; key_chainage_m = HIP chainage (else start), key_struct 'HC@<m>'",
    "curve.start_m": "curve start chainage, m (value = integer metres)",
    "curve.end_m": "curve end chainage, m",
    "curve.hip_m": "HIP chainage, m (when the report has a HIP column)",
    "curve.transition_m": "transition (spiral) length, m; from the curve row or the spiral row just before it",
    "curve.superelevation_pct": "superelevation, %",
    "curve.design_speed_kmph": "design speed printed on the curve row, km/h",
    "curve.hand": "Left / Right (text)",
    "vcurve.pvi_m": "PVI chainage, m; key_chainage_m = PVI, key_struct 'PVI@<m>'",
    "vcurve.elevation_m": "PVI elevation, m",
    "vcurve.grade_in_pct": "grade into the PVI, % (signed)",
    "vcurve.grade_out_pct": "grade out of the PVI, % (signed)",
    "vcurve.curve_type": "Crest / Sag (text)",
    "vcurve.k_value": "K value",
    "vcurve.length_m": "vertical curve length, m",
    "vcurve.design_speed_kmph": "design speed on the PVI row, km/h",
    "gradient.grade_pct": "grade between two consecutive PVIs, % (signed); key_chainage_m = from PVI, key_struct 'G@<m>'",
    "gradient.to_m": "chainage of the next PVI, m",
    "gradient.length_m": "horizontal length of the grade, m",
    "<any>.<attr> with confidence 0": "source cell is a formula without a cached value; value NULL, text gives the reason",
    "curve.not_verifiable": "'row:<reason>' when the whole curve row is unread (radius cell an uncached formula)",
}

H = {"radius": r"^\s*radius\b", "start": r"start\s*(station|ch)", "end": r"end\s*(station|ch)",
     "hip": r"\b(hip|pi|ip)\b", "transition": r"transition|spiral\s*length|^\s*ls\d?\b",
     "e": r"super\s*-?\s*elevation|^\s*e\s*\(?%|^\s*e\s*$", "speed": r"design\s*speed", "hand": r"hand|direction"}
V = {"station": r"pvi\s*(station|ch)", "elevation": r"elev", "grade_in": r"grade\s*in", "grade_out": r"grade\s*out",
     "type": r"curve\s*type", "k": r"^\s*k\b|k\s*value", "length": r"curve\s*length|vc\s*length", "speed": r"design\s*speed"}
H = {k: re.compile(v, re.I) for k, v in H.items()}
V = {k: re.compile(v, re.I) for k, v in V.items()}
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def num(v):
    if is_num(v):
        return float(v)
    m = NUM.search(v) if isinstance(v, str) else None
    return float(m.group(0).replace(",", "")) if m else None


def _cols(hdr, spec):
    return {k: _find(hdr, rx) for k, rx in spec.items()}


def _header(rv, key, spec, limit=15):
    for r, row in enumerate(rv[:limit]):
        if _find(row, spec[key]) is not None:
            return r
    return None


def extract(c, doc, path):
    stats = {"sheets": 0, "h_curves": 0, "radius_values": 0, "pvis": 0, "v_curves": 0, "gradients": 0,
             "uncached_abstained": 0, "uncached_used": 0, "h_sheets_used": 0, "v_sheets_used": 0, "not_read": 0}
    role = doc["role"] or "CURVE_REPORT"
    hidden = {"h": [], "v": []}
    try:
        for title, state, rf, rv in read_sheets(path):
            stats["sheets"] += 1
            for kind, key, spec in (("h", "radius", H), ("v", "grade_in", V)):
                h = _header(rv, key, spec)
                if h is None:
                    continue
                if state == "visible":
                    _read(c, doc["id"], role, kind, title, rf, rv, h, stats)
                else:
                    hidden[kind].append((title, rf, rv, h))
        for kind in ("h", "v"):
            if not stats[f"{kind}_sheets_used"]:
                for title, rf, rv, h in hidden[kind]:
                    _read(c, doc["id"], role, kind, title, rf, rv, h, stats)
    except Exception:
        stats["not_read"] += 1
    c.commit()
    return stats


def _read(c, doc_id, role, kind, title, rf, rv, h, stats):
    stats[f"{kind}_sheets_used"] += 1

    def cell(r, j):
        """(value, ok, text): ok False only for a formula cell without a cached value."""
        if j is None:
            return None, True, None
        f, v = _at(rf, r, j), _at(rv, r, j)
        ft = formula_text(f)
        if ft and v is None:
            return None, False, f"uncached formula: {ft}"[:200]
        return v, True, None

    def fact(entity, attr, r, j, value, key, m, unit=None, raw=None):
        v, ok, why = cell(r, j)
        if not ok:
            stats["uncached_abstained"] += 1
            db.add_fact(c, doc_id, entity, attr, None, sheet=title, cell=cell_name(r + 1, j), extractor=EXTRACTOR,
                        text=why, chainage_m=m, struct=key, unit=unit, confidence=0.0, source_role=role)
            return False
        if value is None:
            return False
        db.add_fact(c, doc_id, entity, attr, value, sheet=title, cell=cell_name(r + 1, j), extractor=EXTRACTOR,
                    text=str(raw if raw is not None else v)[:80], chainage_m=m, struct=key, unit=unit, source_role=role)
        return True

    hdr = rv[h]
    if kind == "h":
        col = _cols(hdr, H)
        for r in range(h + 1, len(rv)):
            rad_v, rad_ok, _ = cell(r, col["radius"])
            if rad_ok and (num(rad_v) or 0) <= 0:
                continue  # tangent / spiral row
            val = {k: cell(r, j)[0] for k, j in col.items()}
            start, end, hip = (chainage_m(val[k]) if val[k] is not None else None for k in ("start", "end", "hip"))
            m = hip if hip is not None else start
            key = f"HC@{m}"
            if not rad_ok:  # abstain on the whole row: radius unknown
                fact("curve", "radius_m", r, col["radius"], None, key, m, "m")
                why = cell(r, col["radius"])[2]
                db.add_fact(c, doc_id, "curve", "not_verifiable", f"row:{why}"[:200], sheet=title,
                            cell=cell_name(r + 1, col["radius"]), extractor=EXTRACTOR, text=why, chainage_m=m,
                            struct=key, source_role=role)
                continue
            stats["h_curves"] += 1
            stats["radius_values"] += fact("curve", "radius_m", r, col["radius"], num(rad_v), key, m, "m")
            for attr, k, v in (("start_m", "start", start), ("end_m", "end", end), ("hip_m", "hip", hip)):
                if col[k] is not None:
                    fact("curve", attr, r, col[k], v, key, m, "m", val[k])
            ls, jls, rls = num(val["transition"]), col["transition"], r
            prev_rad = cell(r - 1, col["radius"])
            if ls is None and jls is not None and r - 1 > h and prev_rad[1] and num(prev_rad[0]) is None \
                    and num(cell(r - 1, jls)[0]) is not None:  # spiral row just before the circular arc
                ls, rls = num(cell(r - 1, jls)[0]), r - 1
            if jls is not None:
                fact("curve", "transition_m", rls, jls, ls, key, m, "m")
            e = num(val["e"])
            if e is not None and abs(e) <= 0.15:
                e = round(e * 100, 4)
            if col["e"] is not None:
                fact("curve", "superelevation_pct", r, col["e"], e, key, m, "%")
            if col["speed"] is not None:
                fact("curve", "design_speed_kmph", r, col["speed"], num(val["speed"]), key, m, "km/h")
            if col["hand"] is not None and isinstance(val["hand"], str) and val["hand"].strip():
                fact("curve", "hand", r, col["hand"], val["hand"].strip(), key, m)
        return
    col = _cols(hdr, V)
    grades = [num(cell(r, col[k])[0]) for r in range(h + 1, len(rv)) for k in ("grade_in", "grade_out") if col[k] is not None]
    grades = [g for g in grades if g is not None]
    pct_hdr = any("%" in str(hdr[col[k]]) for k in ("grade_in", "grade_out") if col[k] is not None)
    scale = 100.0 if grades and not pct_hdr and max(abs(g) for g in grades) <= 0.2 else 1.0
    prev = None
    for r in range(h + 1, len(rv)):
        sv = cell(r, col["station"])[0]
        m = chainage_m(sv) if sv is not None else None
        if m is None:
            continue
        key = f"PVI@{m}"
        stats["pvis"] += 1
        val = {k: cell(r, j)[0] for k, j in col.items()}
        fact("vcurve", "pvi_m", r, col["station"], m, key, m, "m", sv)
        g = {k: (None if num(val[k]) is None else round(num(val[k]) * scale, 6)) for k in ("grade_in", "grade_out")}
        for attr, k, unit in (("elevation_m", "elevation", "m"), ("grade_in_pct", "grade_in", "%"),
                              ("grade_out_pct", "grade_out", "%"), ("k_value", "k", None), ("length_m", "length", "m"),
                              ("design_speed_kmph", "speed", "km/h")):
            if col[k] is not None:
                fact("vcurve", attr, r, col[k], g[k] if k in g else num(val[k]), key, m, unit, val[k])
        if col["type"] is not None and isinstance(val["type"], str) and val["type"].strip():
            stats["v_curves"] += fact("vcurve", "curve_type", r, col["type"], val["type"].strip(), key, m)
        if prev:
            pm, pr, pg = prev
            gkey = f"G@{pm}"
            if fact("gradient", "grade_pct", pr, col["grade_out"], pg, gkey, pm, "%"):
                stats["gradients"] += 1
                fact("gradient", "to_m", r, col["station"], m, gkey, pm, "m", sv)
                fact("gradient", "length_m", r, col["station"], m - pm, gkey, pm, "m", sv)
        prev = (m, r, g["grade_out"]) if col["grade_out"] is not None else None


def main(argv=None):
    from samanvay.agg import fmt
    ap = argparse.ArgumentParser(prog="samanvay.extract.curves")
    ap.add_argument("--pdf", required=True, help="workbook path")
    ap.add_argument("--summary", action="store_true")
    ns = ap.parse_args(argv)
    c = db.connect()
    did = db.insert_document(c, sha256="-", rel_path="input", role="CURVE_REPORT")
    for k, v in extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), ns.pdf).items():
        print(f"{k}={fmt(v)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
