from samanvay.probes.estimate import run


def curves(ns):
    from samanvay.extract import curves as m
    _, sts = run(ns, m, ["CURVE_REPORT"])
    res = {"files": len(sts)}
    for st in sts:
        for k, v in st.items():
            res[k] = res.get(k, 0) + v
    return res


PROBES = {"curves": curves}
