from samanvay import ingest, tables

DRAWING_ROLES = {"TCS_DRAWINGS", "PLAN_PROFILE", "ROAD_FURNITURE", "GAD"}


def probe_tables(ns):
    res = {"files": 0, "pages": 0, "tables": 0, "stitched": 0, "matched": 0, "timeouts": 0, "crashed": 0,
           "second_opinion_unavailable": 0, "agreement_pct": 0.0}
    cmp_ = eq = 0
    for p in ingest.files_with_role(ns.sample, ns.role):
        if p.suffix.lower() != ".pdf":
            continue
        res["files"] += 1
        cap = 5 if ns.role in DRAWING_ROLES else 20
        try:
            tabs, st = tables.extract_tables(str(p), page_cap=cap, hard_cap=ns.role in DRAWING_ROLES,
                                             second_opinion=ns.role not in DRAWING_ROLES)
        except Exception:
            res["crashed"] += 1
            continue
        for k in ("pages", "tables", "stitched", "matched", "timeouts", "second_opinion_unavailable"):
            res[k] += st[k]
        cmp_ += st["cells_compared"]; eq += st["cells_equal"]
    res["agreement_pct"] = round(100.0 * eq / cmp_, 2) if cmp_ else 0.0
    return res


PROBES = {"tables": probe_tables}
