"""Probe: full `samanvay run` on the sample (numbers only). DB and outputs go under private/runs/."""
from samanvay.agg import ROOT


def run(ns):
    from samanvay import cli
    out = ROOT / "private" / "runs"
    s = cli.run(ns.sample, db_path=out / "sample.db", project_id="sample")
    return {"docs": len(s["docs"]), "crashed_docs": len(s["crashed_docs"]), "ttff_s": s["ttff_s"],
            "total_s": s["total_s"], "findings": s["findings"], "passes": s["passes"],
            "not_verifiable": s["not_verifiable"], "rules_crashed": s["rules_crashed"]}


PROBES = {"run": run}
