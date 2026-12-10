from samanvay.probes.estimate import run

DOC_ROLES = ["MAIN_REPORT", "PAVEMENT_REPORT", "TRAFFIC_REPORT", "PATSC_PPT"]


def params(ns):
    from samanvay.extract import params as m
    c, sts = run(ns, m, [ns.role] if ns.role else DOC_ROLES)
    res = {"files": len(sts)}
    for st in sts:
        for k, v in st.items():
            res[k] = res.get(k, 0) + v
    res["params_found"] = c.execute("SELECT COUNT(DISTINCT attribute) FROM fact WHERE entity='param'").fetchone()[0]
    res["docs_with_params"] = sum(st["mentions"] > 0 for st in sts)
    return res


PROBES = {"params": params}
