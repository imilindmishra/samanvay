"""TCS schedule extractor (T-12): applicability rows and the per-type summary.

Rows table = a table whose rows carry a From and To chainage; each row keeps the STATED length and the
computed To - From separately (C02/C05 compare them). Summary table = rows naming a TCS type with a
length and no chainage, plus its Total row. When the document has no summary table, a per-type summary
is DERIVED from the rows (attribute rows_length_m, never total_length_m) so rules still get per-type totals.
"""
import sys

from samanvay.extract import schedtab as S
from samanvay.extract.tcs_dwg import norm_tcs

ROLES = {"TCS_SCHEDULE"}
EXTRACTOR = "tcs_sched"

FACTS = {
    "tcs_row.sr": "serial number as printed",
    "tcs_row.from_m / to_m": "design chainage, m (key_chainage_m = from_m; key_struct = 'TCS#<sr>')",
    "tcs_row.length_m": "STATED length, m",
    "tcs_row.length_calc_m": "computed to_m - from_m, m",
    "tcs_row.tcs_type": "normalised type id 'TCS-1', 'TCS-11B'",
    "tcs_row.side": "side column when present",
    "tcs_row.description": "description text",
    "tcs_type.total_length_m": "STATED total length of the type in the document's summary table, m (key_struct = type)",
    "tcs_type.rows_length_m": "sum of stated row lengths of the type, m (always emitted; key_struct = type)",
    "tcs_type.description": "type description (summary table)",
    "tcs_summary.total_length_m": "STATED grand total of the summary table, m",
    "tcs_summary.rows_length_m": "sum of all stated row lengths, m",
}


def tcs_id(s):
    return norm_tcs(s)   # shared with the drawing reader: 'TCS-21 (A)' -> 'TCS-21A', as on the sheets


def extract(c, doc, path, pages=None):
    st = {k: 0 for k in ("tables", "rows", "rows_parsed", "summary_rows", "summary_rows_stated",
                         "summary_rows_derived", "facts", "not_read")}
    try:
        tabs, _ = S.load(path, pages)
    except Exception:
        st["not_read"] = 1
        return st
    st["tables"] = len(tabs)
    per_type, total = {}, 0.0
    stated_tables = []
    for t in tabs:
        cols = S.ch_cols(t)
        if not cols:
            if any(tcs_id(" ".join(r)) for r in t.body):
                stated_tables.append(t)
            continue
        jt = S.col(t, "tcs") or next((j for j in range(t.ncols) if sum(bool(tcs_id(S.cell(r, j))) for r in t.body) > len(t.body) / 2), None)
        jl, jd, js = S.col(t, "length"), S.col(t, "description", "type of"), S.col(t, "side")
        for i, row in enumerate(t.body):
            if S.skip_row(row, cols) or S.TOTAL.search(" ".join(row[:2])):
                continue
            st["rows"] += 1
            chs = S.row_chainages(row, cols)
            typ = tcs_id(S.cell(row, jt)) if jt is not None else None
            length = S.num(S.cell(row, jl))
            if len(chs) >= 2 and typ and length is not None:
                st["rows_parsed"] += 1
            if not chs:
                continue
            a = {"sr": S.cell(row, 0), "from_m": (chs[0].m, "m"), "tcs_type": typ, "length_m": (length, "m"),
                 "side": S.cell(row, js), "description": S.cell(row, jd)}
            if len(chs) >= 2:
                a["to_m"] = (chs[1].m, "m")
                a["length_calc_m"] = (chs[1].m - chs[0].m, "m")
            st["facts"] += S.emit(c, doc, t, i, "tcs_row", a, extractor=EXTRACTOR, chainage_m=chs[0].m,
                                  struct=f"TCS#{S.cell(row, 0) or i + 1}")
            if typ and length is not None:
                per_type[typ] = per_type.get(typ, 0.0) + length
                total += length
    for t in stated_tables:
        jl = S.col(t, "total", "length")
        for i, row in enumerate(t.body):
            v = S.num(S.cell(row, jl)) if jl is not None else S.num(row[-1])
            typ = tcs_id(" ".join(row[:2]))
            if typ and v is not None:
                st["facts"] += S.emit(c, doc, t, i, "tcs_type", {"total_length_m": (v, "m"),
                                      "description": S.cell(row, S.col(t, "description"))},
                                      extractor=EXTRACTOR, struct=typ, section="summary")
                st["summary_rows_stated"] += 1
            elif S.TOTAL.search(" ".join(row)) and v is not None:
                st["facts"] += S.emit(c, doc, t, i, "tcs_summary", {"total_length_m": (v, "m")},
                                      extractor=EXTRACTOR, section="summary")
    from samanvay import db
    for typ, v in sorted(per_type.items()):
        db.add_fact(c, doc["id"], "tcs_type", "rows_length_m", round(v, 3), unit="m", extractor=EXTRACTOR,
                    struct=typ, text=f"sum of {typ} row lengths", source_role=doc["role"], section="derived")
        st["facts"] += 1
    if per_type:
        db.add_fact(c, doc["id"], "tcs_summary", "rows_length_m", round(total, 3), unit="m", extractor=EXTRACTOR,
                    text="sum of all row lengths", source_role=doc["role"], section="derived")
        st["facts"] += 1
    st["summary_rows_derived"] = 0 if st["summary_rows_stated"] else len(per_type)
    st["summary_rows"] = st["summary_rows_stated"] or st["summary_rows_derived"]
    st["rows_parsed_pct"] = round(100.0 * st["rows_parsed"] / st["rows"], 2) if st["rows"] else 0.0
    c.commit()
    return st


if __name__ == "__main__":
    sys.exit(S.cli(sys.modules[__name__], "TCS_SCHEDULE"))
