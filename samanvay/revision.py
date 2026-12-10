"""Revision diff (T-47): compare the findings of a re-submitted package with the previous run.

Identity of a finding = rule id + outcome key ("<attribute>:<identity>"), i.e. the fingerprint without the
chainage (a revised package may shift a chainage slightly). Each previous FINDING becomes
  still_open    - the same identity is a FINDING again,
  resolved      - the rule ran on the new package, every document role it relied on is present, and it no longer finds it,
  not_rechecked - a document role it relied on is missing from the new package, or the rule did not run.
FINDINGs of the new run with no previous identity are `new`.
"""
import re

STATES = ("still_open", "resolved", "not_rechecked", "new")


def identity(fingerprint):
    return re.sub(r"#\d+$", "", fingerprint or "").rsplit("|", 1)[0]


def _findings(c, run_id):
    return {identity(r["fingerprint"]): dict(r) for r in c.execute(
        "SELECT id, rule_id, severity, message, fingerprint, key_chainage_m FROM finding WHERE run_id=? AND status='FINDING'"
        " ORDER BY id", (run_id,))}


def diff(c, old_run, new_run):
    old, new = _findings(c, old_run), _findings(c, new_run)
    roles_new = {r[0] for r in c.execute("SELECT DISTINCT role FROM document WHERE run_id=?", (new_run,))}
    ran = {r[0] for r in c.execute("SELECT rule_id FROM rule_stat WHERE run_id=? AND examined + findings + passes"
                                   " + not_verifiable > 0", (new_run,))}
    out = {s: [] for s in STATES}
    for ident, f in old.items():
        roles = {r[0] for r in c.execute("SELECT DISTINCT d.role FROM evidence e JOIN fact fa ON fa.id=e.fact_id"
                                         " JOIN extract x ON x.id=fa.extract_id JOIN document d ON d.id=x.doc_id"
                                         " WHERE e.finding_id=?", (f["id"],))}
        if ident in new:
            state = "still_open"
        elif f["rule_id"] in ran and roles <= roles_new:
            state = "resolved"
        else:
            state = "not_rechecked"
        out[state].append({"identity": ident, "old": f, "new": new.get(ident), "missing_roles": sorted(roles - roles_new)})
    out["new"] = [{"identity": i, "old": None, "new": f} for i, f in new.items() if i not in old]
    out["counts"] = {s: len(out[s]) for s in STATES}
    return out


def add_args(p):
    p.add_argument("--db", required=True)
    p.add_argument("--old", type=int, required=True)
    p.add_argument("--new", type=int, required=True)


def cli(ns):
    from samanvay import db
    d = diff(db.connect(ns.db), ns.old, ns.new)
    print(" ".join(f"{k}={v}" for k, v in d["counts"].items()))
    return 0
