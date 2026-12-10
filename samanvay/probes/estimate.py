"""Probes for the workbook and report extractors (T-13 estimate, T-14 curves, T-15 params): numbers only."""
from samanvay import db, ingest


def run(ns, module, roles):
    """Run module.extract on every sample file of the given roles (in-memory DB); returns (conn, [stats])."""
    c = db.connect(ns.db or ":memory:")
    out = []
    for role in roles:
        for p in ingest.files_with_role(ns.sample, role):
            did = db.insert_document(c, sha256=ingest.sha256_file(p), rel_path=p.name, role=role)
            out.append(module.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), str(p)))
    return c, out


def estimate(ns):
    from samanvay.extract import estimate as m
    _, sts = run(ns, m, ["COST_ESTIMATE"])
    res = {"files": len(sts)}
    for st in sts:
        for k, v in st.items():
            if k != "items_with_qty_rate_amount_pct":
                res[k] = res.get(k, 0) + v
    res["items_with_qty_rate_amount_pct"] = round(100.0 * res.get("items_with_qty_rate_amount", 0) / res["items"], 2) \
        if res.get("items") else 0.0
    return res


PROBES = {"estimate": estimate}
