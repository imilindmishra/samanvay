"""Probe: run rule families on the sample (numbers only).

python -m samanvay.agg rules --sample DIR [--family BOQ ...] [--db private/sample_rules.sqlite]
The sample DB (ingest + every extractor) is built once under private/ and reused; delete it to rebuild.
"""
import argparse
from pathlib import Path

from samanvay import db
from samanvay.agg import ROOT

DEFAULT_DB = ROOT / "private" / "sample_rules.sqlite"


def sample_db(ns):
    """(conn, run_id) of the cached sample DB, building it when missing."""
    path = Path(ns.db or DEFAULT_DB)
    if not path.exists():  # build under a temp name so an interrupted build is never reused
        from samanvay.extract_all import extract_all
        tmp = path.with_suffix(".building")
        tmp.unlink(missing_ok=True)
        c = db.connect(str(tmp))
        extract_all(c, ns.sample, db.insert_run(c, project_id="sample", started="probe"))
        c.commit(); c.close()
        tmp.rename(path)
    c = db.connect(str(path))
    return c, c.execute("SELECT id FROM run ORDER BY id DESC LIMIT 1").fetchone()[0]


def rules(ns):
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", action="append", default=[])
    a, _ = ap.parse_known_args(ns.extra)
    from samanvay.rules.engine import run_rules
    c, run = sample_db(ns)
    s = run_rules(c, run, only=a.family or None)
    return {k: (len(v) if isinstance(v, list) else v) for k, v in s.items() if k != "ruleset_sha"}


PROBES = {"rules": rules}
