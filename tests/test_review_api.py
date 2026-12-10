"""T-29 review API: A/M/R + bulk accept, hash chain after 50 scripted actions, viewer sandbox, review card, exports route.
Synthetic data only (synth_v1 + hand-made findings, tests/synth_run.py)."""
import json, os, tempfile, unittest
from pathlib import Path

from samanvay import LABEL, audit, db
from samanvay.web import app as webapp, auth
from tests import synth_run
from tests.test_web import PW, Client, Server


class ReviewApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dbp = str(Path(cls.tmp.name) / "app.db")
        c = auth.connect(cls.dbp)
        cls.uid = {n: auth.create_user(c, n, PW, r) for n, r in
                   [("officer1", "officer"), ("viewer1", "viewer"), ("admin1", "admin")]}
        cls.priv = auth.create_project(c, "Synthetic private", owner_id=cls.uid["officer1"])
        auth.add_member(c, cls.priv, cls.uid["viewer1"])
        cls.fx = synth_run.build(c, cls.priv)
        cls.run_id = cls.fx["run"]
        demo = auth.create_project(c, "Synthetic demo", visibility="public-demo")
        cls.f_demo = db.insert_finding(c, run_id=db.insert_run(c, project_id=demo), rule_id="C01", status="FINDING",
                                       severity="Minor", message="Synthetic demo finding")
        c.commit()
        c.close()
        rd = Path(cls.tmp.name) / "runs" / str(cls.run_id)
        rd.mkdir(parents=True)
        os.symlink(synth_run.SYNTH, rd / "input")  # lazy evidence rendering from the run's input folder
        cls.srv = Server(webapp.create_app(cls.dbp))
        cls.anon = Client(cls.srv.base)
        cls.c = {}
        for n in cls.uid:
            cls.c[n] = Client(cls.srv.base)
            assert cls.c[n].login(n)[0] == 200

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def db(self):
        return auth.connect(self.dbp)

    def post(self, who, body, path="/api/review"):
        st, _, out = self.c[who].req("POST", path, body)
        return st, (json.loads(out) if out else None)

    def count(self, table="review"):
        c = self.db()
        try:
            return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            c.close()

    def test_50_scripted_actions_chain_verifies(self):
        f = self.fx["open"]
        script = [
            lambda i: {"finding_id": f[i % 4], "verdict": "ACCEPT"},
            lambda i: {"finding_id": f[i % 4], "verdict": "REJECT", "reason": f"Wrong extraction: action {i}"},
            lambda i: {"finding_id": f[i % 4], "verdict": "MODIFY", "new_severity": ("Major", "Minor")[i % 2],
                       "reason": "severity re-assessed"},
            lambda i: {"finding_id": f[i % 4], "verdict": "MODIFY", "new_text": f"Reworded observation {i}",
                       "reason": "clearer wording"},
            lambda i: {"finding_id": f[i % 4], "verdict": "NOTE", "reason": f"note {i}"},
            lambda i: ("bulk", {"finding_ids": [f[0], f[1]], "verdict": "ACCEPT"}),
        ]
        n0, rows = self.count(), 0
        for i in range(50):
            body = script[i % len(script)](i)
            if isinstance(body, tuple):
                st, out = self.post("officer1", body[1], "/api/review/bulk")
                self.assertEqual((st, out["count"], out["sandbox"]), (200, 2, 0), out)
                rows += 2
            else:
                st, out = self.post("officer1", {**body, "officer": "someone-else"})  # identity comes from the session
                self.assertEqual(st, 200, out)
                self.assertEqual((out["officer"], out["sandbox"]), ("officer1", 0))
                rows += 1
        c = self.db()
        ok, n, bad = audit.verify(c)
        self.assertEqual((ok, n, bad), (True, n0 + rows, None))
        self.assertEqual({r[0] for r in c.execute("SELECT officer FROM review")}, {"officer1"})
        mod = c.execute("SELECT reason FROM review WHERE verdict='MODIFY' AND reason LIKE 'Modified text:%' LIMIT 1").fetchone()
        self.assertIn("Remark: clearer wording", mod[0])
        c.close()
        # tampering with a row (bypassing the trigger is impossible; simulate on a copy) breaks the chain
        cp = self.db()
        mem = db.connect(":memory:")
        cp.backup(mem)
        mem.execute("DROP TRIGGER review_no_update")
        mem.execute("UPDATE review SET verdict='ACCEPT' WHERE id=(SELECT MIN(id) FROM review WHERE verdict='REJECT')")
        self.assertFalse(audit.verify(mem)[0])
        cp.close()

    def test_validation(self):
        f = self.fx["open"][0]
        for body in ({"finding_id": f, "verdict": "REJECT"},
                     {"finding_id": f, "verdict": "REJECT", "reason": "   "},
                     {"finding_id": f, "verdict": "MODIFY", "new_severity": "Major"},          # remark required
                     {"finding_id": f, "verdict": "MODIFY", "reason": "x"},                    # nothing modified
                     {"finding_id": f, "verdict": "MODIFY", "new_severity": "Huge", "reason": "x"},
                     {"finding_id": f, "verdict": "ACCEPT", "new_severity": "Minor"},
                     {"finding_id": f, "verdict": "APPROVE"},
                     {"finding_id": f, "verdict": "NOTE"},
                     {"finding_id": f, "verdict": "REJECT", "reason": "x" * 2001}):
            self.assertEqual(self.post("officer1", body)[0], 422, body)
        for body in ({"finding_ids": [f], "verdict": "REJECT", "reason": "x"}, {"finding_ids": [], "verdict": "ACCEPT"},
                     {"finding_ids": list(range(1, 502)), "verdict": "ACCEPT"}):
            self.assertEqual(self.post("officer1", body, "/api/review/bulk")[0], 422, body)
        self.assertEqual(self.post("officer1", {"finding_id": 99999, "verdict": "ACCEPT"})[0], 404)
        self.assertEqual(self.post("officer1", {"finding_ids": [f, 99999]}, "/api/review/bulk")[0], 404)
        self.assertEqual(self.anon.req("POST", "/api/review/bulk", {"finding_ids": [f]})[0], 401)

    def test_viewer_reviews_in_sandbox(self):
        f = self.fx["open"][2]
        real, sand = self.count(), self.count("sandbox_review")
        st, out = self.post("viewer1", {"finding_id": f, "verdict": "REJECT", "reason": "Not applicable"})
        self.assertEqual((st, out["sandbox"], out["officer"]), (200, 1, "viewer1"))
        st, out = self.post("viewer1", {"finding_ids": [f], "verdict": "ACCEPT"}, "/api/review/bulk")
        self.assertEqual((st, out["sandbox"]), (200, 1))
        self.assertEqual(self.count(), real)                      # the real audit log is untouched
        self.assertEqual(self.count("sandbox_review"), sand + 2)
        c = self.db()
        self.assertTrue(audit.verify(c, "sandbox_review")[0])
        c.close()
        mine = {r["id"]: r for r in json.loads(self.c["viewer1"].req("GET", f"/api/findings?run={self.run_id}")[2])}
        self.assertEqual((mine[f]["review_verdict"], mine[f]["review_officer"]), ("ACCEPT", "viewer1"))
        theirs = {r["id"]: r for r in json.loads(self.c["officer1"].req("GET", f"/api/findings?run={self.run_id}")[2])}
        self.assertNotEqual(theirs[f]["review_officer"], "viewer1")
        det = json.loads(self.c["viewer1"].req("GET", f"/api/finding/{f}")[2])
        self.assertEqual(det["sandbox"], 1)
        self.assertTrue(all(r["officer"] == "viewer1" for r in det["reviews"]))

    def test_public_demo_read_only_for_officers(self):
        self.assertEqual(self.post("officer1", {"finding_id": self.f_demo, "verdict": "ACCEPT"})[0], 403)
        self.assertEqual(self.post("officer1", {"finding_ids": [self.f_demo]}, "/api/review/bulk")[0], 403)
        self.assertEqual(self.anon.req("GET", f"/api/finding/{self.f_demo}")[0], 200)  # but readable

    def test_review_card_why_clauses_and_evidence(self):
        f_cross, f_cell, _, f_clause = self.fx["open"]
        st, _, body = self.c["officer1"].req("GET", f"/api/finding/{f_cross}")
        self.assertEqual(st, 200)
        d = json.loads(body)
        self.assertEqual((d["obs"], d["finding"]["label"]), (f"OBS-{f_cross:04d}", LABEL))
        self.assertTrue(d["explain"])
        self.assertEqual(d["params"], {"chainage_tol_m": 10})
        self.assertEqual([it["side"] for it in d["evidence"]], ["a", "b"])  # both sides of a cross-document finding
        for it in d["evidence"]:
            self.assertEqual(it["kind"], "crop")
            self.assertTrue(it["page"] and it["rel_path"] and it["sha256"])
            st, hd, png = self.c["officer1"].req("GET", it["url"])
            self.assertEqual((st, hd["Content-Type"], png[:4]), (200, "image/png", b"\x89PNG"))
            self.assertNotIn(self.tmp.name, json.dumps(it))  # no server paths leak
        st, hd, _ = self.c["viewer1"].req("GET", f"/api/evidence/{f_cross}.png")  # first crop
        self.assertEqual((st, hd["Content-Type"]), (200, "image/png"))
        d = json.loads(self.c["officer1"].req("GET", f"/api/finding/{f_cell}")[2])
        self.assertEqual((d["evidence"][0]["kind"], d["evidence"][0]["card"]["sheet"]), ("cell", "Bridge"))
        self.assertIsNone(d["evidence"][0]["url"])
        d = json.loads(self.c["officer1"].req("GET", f"/api/finding/{f_clause}")[2])
        self.assertEqual([(c["id"], c["status"]) for c in d["clauses"]][0][0], "R001")
        self.assertIn(d["clauses"][0]["status"], ("VERIFIED", "UNVERIFIED"))
        self.assertEqual(self.anon.req("GET", f"/api/finding/{f_cross}")[0], 401)
        self.assertEqual(self.c["officer1"].req("GET", f"/api/evidence/{f_cross}/9.png")[0], 404)

    def test_exports_route(self):
        st, hd, body = self.c["officer1"].req("GET", f"/api/runs/{self.run_id}/export/xlsx")
        self.assertEqual((st, body[:2]), (200, b"PK"))
        self.assertIn("observation_register", hd["Content-Disposition"])
        st, hd, body = self.c["officer1"].req("GET", f"/api/runs/{self.run_id}/export/pdf?final=1")
        self.assertEqual((st, body[:4]), (200, b"%PDF"))
        self.assertIn("final", hd["Content-Disposition"])
        self.assertEqual(self.c["officer1"].req("GET", f"/api/runs/{self.run_id}/export/exe")[0], 404)
        self.assertEqual(self.anon.req("GET", f"/api/runs/{self.run_id}/export/csv")[0], 401)

    def test_review_screen_assets(self):
        st, _, body = self.anon.req("GET", "/")
        self.assertIn('src="/static/review.js"', body.decode())
        self.assertNotIn("<script>", body.decode())  # CSP: no inline scripts
        st, _, js = self.anon.req("GET", "/static/review.js")
        self.assertEqual(st, 200)
        for needle in (b"viewReview", b"/api/review/bulk", b"/api/finding/", b"Reject"):
            self.assertIn(needle, js)


if __name__ == "__main__":
    unittest.main()
