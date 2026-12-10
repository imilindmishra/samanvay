"""UI support API: undo a decision (REOPEN), run meta, coverage names, active job per project. Synthetic data only."""
import json, sqlite3, tempfile, unittest
from pathlib import Path

from samanvay import audit, db, exports, jobs
from samanvay.docnames import NAMES
from samanvay.web import app as webapp, auth
from tests import synth_run
from tests.test_web import PW, Client, Server


class UiApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dbp = str(Path(cls.tmp.name) / "app.db")
        c = auth.connect(cls.dbp)
        cls.uid = {n: auth.create_user(c, n, PW, r) for n, r in [("officer1", "officer"), ("viewer1", "viewer")]}
        cls.priv = auth.create_project(c, "Synthetic private", owner_id=cls.uid["officer1"])
        auth.add_member(c, cls.priv, cls.uid["viewer1"])
        cls.fx = synth_run.build(c, cls.priv)
        cls.run_id = cls.fx["run"]
        c.commit()
        c.close()
        cls.srv = Server(webapp.create_app(cls.dbp))
        cls.c = {}
        for n in cls.uid:
            cls.c[n] = Client(cls.srv.base)
            assert cls.c[n].login(n)[0] == 200

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def get(self, path, who="officer1"):
        st, _, out = self.c[who].req("GET", path)
        self.assertEqual(st, 200, out)
        return json.loads(out)

    def post(self, body, who="officer1", path="/api/review"):
        st, _, out = self.c[who].req("POST", path, body)
        return st, json.loads(out)

    def finding(self, fid, who="officer1"):
        return next(f for f in self.get(f"/api/findings?run={self.run_id}", who) if f["id"] == fid)

    def final_ids(self):
        c = auth.connect(self.dbp)
        try:
            return {r["id"] for r in exports.findings(c, self.run_id, accepted_only=True)}
        finally:
            c.close()

    def test_accept_then_reopen_is_pending(self):
        fid = self.fx["open"][0]
        self.assertEqual(self.post({"finding_id": fid, "verdict": "ACCEPT"})[0], 200)
        self.assertEqual(self.finding(fid)["review_verdict"], "ACCEPT")
        self.assertIn(fid, self.final_ids())
        st, out = self.post({"finding_id": fid, "verdict": "REOPEN"})
        self.assertEqual((st, out["verdict"], out["sandbox"]), (200, "REOPEN", 0), out)
        f = self.finding(fid)
        self.assertEqual([f[f"review_{k}"] for k in ("verdict", "officer", "reason", "new_severity")], [None] * 4)
        self.assertNotIn(fid, self.final_ids())
        st, _, data = self.c["officer1"].req("GET", f"/api/runs/{self.run_id}/export/csv?final=1")
        self.assertEqual(st, 200)
        self.assertNotIn(exports.obs_id(fid), data.decode("utf-8", "replace"))
        hist = self.get(f"/api/finding/{fid}")["reviews"]  # the undo stays on record
        self.assertEqual([(r["verdict"], r["reason"]) for r in hist][-2:], [("ACCEPT", None), ("REOPEN", "Decision undone")])
        au = self.get(f"/api/projects/{self.priv}/audit")
        self.assertTrue(au["chain_ok"])
        self.assertEqual(au["rows"][0]["verdict"], "REOPEN")
        c = auth.connect(self.dbp)
        self.assertTrue(audit.verify(c)[0])
        c.close()
        self.assertEqual(self.post({"finding_id": fid, "verdict": "NOTE", "reason": "n"})[0], 200)  # notes do not decide
        self.assertIsNone(self.finding(fid)["review_verdict"])
        self.assertEqual(self.post({"finding_ids": [fid], "verdict": "REOPEN"}, path="/api/review/bulk")[0], 422)

    def test_modify_then_reopen_restores_machine_values(self):
        fid = self.fx["open"][2]  # machine severity Minor
        st, _ = self.post({"finding_id": fid, "verdict": "MODIFY", "new_severity": "Critical", "new_text": "Reworded",
                           "reason": "worse"})
        self.assertEqual(st, 200)
        self.assertEqual(self.finding(fid)["review_new_severity"], "Critical")
        self.assertEqual(self.post({"finding_id": fid, "verdict": "REOPEN", "reason": "mistake"})[0], 200)
        self.assertIsNone(self.finding(fid)["review_new_severity"])
        c = auth.connect(self.dbp)
        row = next(r for r in exports.findings(c, self.run_id) if r["id"] == fid)
        c.close()
        self.assertEqual((row["severity"], row["verdict"], row["review_status"]), ("Minor", None, "Pending officer review"))
        self.assertEqual(row["message"], row["machine_message"])
        st, _, html = self.c["officer1"].req("GET", f"/api/runs/{self.run_id}/export/html")
        self.assertEqual(st, 200)
        self.assertNotIn("Reworded", html.decode("utf-8", "replace"))

    def test_viewer_reopen_stays_in_sandbox(self):
        fid = self.fx["open"][1]
        self.assertEqual(self.post({"finding_id": fid, "verdict": "ACCEPT"}, "viewer1")[0], 200)
        st, out = self.post({"finding_id": fid, "verdict": "REOPEN"}, "viewer1")
        self.assertEqual((st, out["sandbox"]), (200, 1))
        self.assertIsNone(self.finding(fid, "viewer1")["review_verdict"])
        c = auth.connect(self.dbp)
        self.assertTrue(audit.verify(c, "sandbox_review")[0])
        c.close()

    def test_old_store_is_widened_in_place(self):
        p = str(Path(self.tmp.name) / "old.db")
        c = sqlite3.connect(p)
        old = db.SCHEMA.read_text().replace(",'REOPEN'", "")
        self.assertNotIn("REOPEN", old)
        c.executescript(old)
        c.close()
        c = db.connect(p)
        db.insert_rule(c, id="X")
        fid = db.insert_finding(c, run_id=db.insert_run(c), rule_id="X", status="FINDING")
        audit.append_review(c, fid, "o", "ACCEPT")
        with self.assertRaises(sqlite3.IntegrityError):
            audit.append_review(c, fid, "o", "REOPEN")
        other = db.connect(p)  # a second open connection picks the change up
        audit.allow_reopen(c)
        audit.allow_reopen(c)  # no-op the second time
        audit.append_review(other, fid, "o", "REOPEN")
        self.assertEqual(audit.verify(c), (True, 2, None))
        with self.assertRaises(sqlite3.IntegrityError):
            audit.append_review(c, fid, "o", "BOGUS")
        with self.assertRaises(sqlite3.DatabaseError):  # still append-only
            c.execute("DELETE FROM review")
        c.close(); other.close()

    def test_run_meta(self):
        m = self.get(f"/api/runs/{self.run_id}/meta")
        self.assertEqual((m["run"], m["project"], m["project_id"], m["visibility"]),
                         (self.run_id, "Synthetic private", self.priv, "private"))
        self.assertIn("started", m)
        self.assertEqual(m["names"], NAMES)
        self.assertEqual(m["counts"], {"findings": 4, "not_verifiable": 1})

    def test_coverage_names(self):
        cov = self.get(f"/api/coverage?run={self.run_id}")
        rules = {r["rule_id"]: r for r in cov["rules"]}
        self.assertEqual(len(cov["rules"]), 3)
        self.assertEqual((rules["C01"]["title"], rules["C01"]["family"], rules["C01"]["findings"]),
                         ("Project limits agree", "CHAINAGE", 2))
        self.assertTrue(cov["documents"])
        for d in cov["documents"]:
            self.assertEqual(d["name"], NAMES.get(d["role"]))
        self.assertTrue(any(d["name"] for d in cov["documents"]))

    def test_projects_active_job(self):
        mine = lambda: next(p for p in self.get("/api/projects") if p["id"] == self.priv)
        self.assertIsNone(mine()["active_job"])
        c = auth.connect(self.dbp)
        done = jobs.create(c, self.priv, "/nonexistent", self.uid["officer1"], ["a.pdf"])
        jobs.update(c, done, status="done")
        self.assertIsNone(mine()["active_job"])
        jobs.create(c, self.priv, "/nonexistent", self.uid["officer1"], ["a.pdf"])
        jid = jobs.create(c, self.priv, "/nonexistent", self.uid["officer1"], ["a.pdf", "b.pdf", "c.pdf"])
        jobs.update(c, jid, status="running", docs=[{"rel_path": "a.pdf", "done": 1}, {"rel_path": "b.pdf", "done": 0},
                                                    {"rel_path": "c.pdf", "done": 1}])
        self.assertEqual(mine()["active_job"], {"id": jid, "status": "running", "docs_done": 2, "docs_total": 3})
        jobs.update(c, jid, status="failed")
        self.assertEqual(mine()["active_job"]["status"], "queued")
        c.execute("DELETE FROM job")
        c.commit()
        c.close()


if __name__ == "__main__":
    unittest.main()
