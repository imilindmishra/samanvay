"""Helpers for rule tests (T-22/T-23/T-25): a private copy of a fixture DB, a tiny in-memory package, run + read."""
from samanvay import db
from samanvay.extract_all import fixture_db
from samanvay.rules.engine import run_rules


def fixture_copy(name):
    """Copy of the cached fixture DB (rules write findings; the cache must stay untouched)."""
    c0, run = fixture_db(name)
    c = db.connect(":memory:")
    c0.backup(c)
    return c, run


class Pkg:
    """In-memory run with one document per role; fact(role, entity, attribute, value, **kw) -> fact id."""

    def __init__(self, started=None, names=None):
        self.c = db.connect(":memory:")
        self.run = db.insert_run(self.c, project_id="t", started=started)
        self.docs, self.names = {}, names or {}

    def doc(self, role):
        if role not in self.docs:
            self.docs[role] = db.insert_document(self.c, run_id=self.run, sha256=role,
                                                 rel_path=self.names.get(role, f"{role.lower()}.pdf"), role=role)
        return self.docs[role]

    def fact(self, role, entity, attribute, value, **kw):
        return db.add_fact(self.c, self.doc(role), entity, attribute, value, source_role=role, extractor="test", **kw)


def run(c, run_id, *rule_ids):
    """Run rules; returns {status: [finding rows]} (also 'all') for those rules."""
    s = run_rules(c, run_id, only=list(rule_ids))
    assert s["crashed"] == 0, s
    rows = c.execute(f"SELECT * FROM finding WHERE run_id=? AND rule_id IN ({','.join('?' * len(rule_ids))})",
                     [run_id, *rule_ids]).fetchall()
    out = {"all": rows}
    for r in rows:
        out.setdefault(r["status"], []).append(r)
    return out


def keys(rows, status="FINDING"):
    return sorted(r["fingerprint"].split("|")[1] for r in rows.get(status, []))
