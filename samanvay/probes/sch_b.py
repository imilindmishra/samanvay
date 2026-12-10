"""Schedule B probes (T-09, T-10): run the extractor on every SCHEDULE_B pdf of --sample."""
from pathlib import Path

from samanvay import db, ingest
from samanvay.extract import sch_b

ROOT = Path(__file__).resolve().parents[2]
XLSX_COLS = ["row_id", "struct", "type", "type_family", "chainage_text", "chainage_m", "span_text", "span_arrangement",
             "n_spans", "span_m", "overall_length_m", "width_m", "vertical_clearance_m", "height_m", "skew_deg",
             "disposition", "crossing", "page", "section", "text"]
_CACHE = {}


def run(ns):
    """[(parse result, store stats)] per Schedule B pdf, cached per process; facts go to --db or memory."""
    key = (str(ns.sample), ns.db)
    if key not in _CACHE:
        c = db.connect(ns.db or ":memory:")
        out = []
        for p in ingest.files_with_role(ns.sample, "SCHEDULE_B"):
            if p.suffix.lower() != ".pdf":
                continue
            doc_id = db.insert_document(c, sha256=ingest.sha256_file(p), rel_path=p.name, role="SCHEDULE_B")
            doc = c.execute("SELECT * FROM document WHERE id=?", (doc_id,)).fetchone()
            try:
                res = sch_b.parse(p)
            except Exception:
                out.append((None, {"not_read": 1}))
                continue
            out.append((res, sch_b.store(c, doc, res)))
        _CACHE[key] = (c, out)
    return _CACHE[key]


def write_xlsx(structs, path):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "structures"
    ws.append(XLSX_COLS)
    for n, r in enumerate(structs, 1):
        r = dict(r, row_id=f"S{n:03d}")
        ws.append([r.get(k) for k in XLSX_COLS])
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def pct(a, b):
    return round(100.0 * a / b, 2) if b else 0.0


def structures(ns):
    c, out = run(ns)
    recs = [r for res, _ in out if res for r in res["structures"]]
    with_span_col = [r for r in recs if r["has_span_col"]]
    write_xlsx(recs, ns.out or ROOT / "private" / "inspect" / "sch_b_structures.xlsx")
    fam = lambda f: sum(r["type_family"] == f for r in recs)
    return {"files": len(out), "not_read": sum(st.get("not_read", 0) for _, st in out), "structures": len(recs),
            "with_chainage_pct": pct(sum(r["chainage_m"] is not None for r in recs), len(recs)),
            "with_type_pct": pct(sum(bool(r["type"]) for r in recs), len(recs)),
            "span_parse_fail_pct": pct(sum(not r["terms"] for r in with_span_col), len(with_span_col)),
            "bridges": fam("bridge"), "culverts": fam("culvert"), "underpasses": fam("underpass"),
            "structure_facts": c.execute("SELECT count(*) FROM fact WHERE entity='structure'").fetchone()[0]}


def other(ns):
    c, out = run(ns)
    res = [r for r, _ in out if r]
    ranges = [x for r in res for x in r["ranges"]]
    junctions = [x for r in res for x in r["junctions"]]
    n = lambda q: c.execute(q).fetchone()[0]
    return {"files": len(out),
            "project_limits_found": sum(r["text"]["project"] is not None for r in res),
            "range_rows": len(ranges),
            "range_rows_parsed_pct": pct(sum(x["from_m"] is not None and x["to_m"] is not None for x in ranges),
                                         len(ranges)),
            "stated_totals": n("SELECT count(*) FROM fact WHERE attribute IN ('stated_total_m','stated_count')"),
            "junctions": len(junctions),
            "junctions_with_chainage_pct": pct(sum(x["chainage_m"] is not None for x in junctions), len(junctions)),
            "tcs_types": n("SELECT count(DISTINCT key_struct) FROM fact WHERE entity='tcs_type'"),
            "facilities": n("SELECT count(*) FROM fact WHERE entity='facility'"),
            "row_facts": n("SELECT count(*) FROM fact WHERE entity='row_width'")}


PROBES = {"sch_b_structures": structures, "sch_b_other": other}
