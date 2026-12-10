"""Probes for the schedule extractors (T-08 sch_a, T-11 sch_cd, T-12 tcs_sched): numbers only."""
from pathlib import Path

from samanvay import db, ingest

ROOT = Path(__file__).resolve().parents[2]


def _run(ns, module, roles, inspect=None):
    total = {"files": 0}
    for role in roles:
        for p in ingest.files_with_role(ns.sample, role):
            if p.suffix.lower() != ".pdf":
                continue
            c = db.connect(":memory:")
            doc = c.execute("SELECT * FROM document WHERE id=?", (db.insert_document(
                c, sha256=ingest.sha256_file(p), rel_path=p.name, role=role),)).fetchone()
            kw = {"inspect": inspect} if inspect is not None else {}
            st = module.extract(c, doc, str(p), **kw)
            total["files"] += 1
            for k, v in st.items():
                if isinstance(v, (int, float)) and not k.endswith("_pct"):
                    total[k] = total.get(k, 0) + v
            c.close()
    return total


def pct(a, b):
    return round(100.0 * a / b, 2) if b else 0.0


def probe_sch_a(ns):
    from samanvay.extract import sch_a
    rows = []
    r = _run(ns, sch_a, ["SCHEDULE_A"], inspect=rows)
    r["rows_with_chainage_pct"] = pct(r.get("rows_with_chainage", 0), r.get("rows", 0))
    r["chainage_parse_fail_pct"] = pct(r.get("chainage_parse_fail", 0), r.get("rows", 0))
    out = Path(ns.out) if ns.out else ROOT / "private" / "inspect" / "sch_a.xlsx"
    if rows:
        sch_a.write_inspect(rows, out)
        r["inspect_rows"] = len(rows)
    return r


def probe_sch_cd(ns):
    from samanvay.extract import sch_cd
    r = _run(ns, sch_cd, ["SCHEDULE_C", "SCHEDULE_D"])
    r["facility_rows_parsed_pct"] = pct(r.get("facility_rows_parsed", 0), r.get("facility_rows", 0))
    return r


def probe_tcs_sched(ns):
    from samanvay.extract import tcs_sched
    r = _run(ns, tcs_sched, ["TCS_SCHEDULE"])
    r["rows_parsed_pct"] = pct(r.get("rows_parsed", 0), r.get("rows", 0))
    return r


PROBES = {"sch_a": probe_sch_a, "sch_cd": probe_sch_cd, "tcs_sched": probe_tcs_sched}
