"""T-50: synth_v1 zip upload → worker job done → every planted defect found; zip-slip, zip bomb, oversize and bad types
rejected; worker crash / timeout → job failed while the web stays up; deleting a project's data removes its files.
Synthetic fixtures only; one extractor process (workers=1)."""
import io, json, os, secrets, signal, tempfile, time, unittest, urllib.error, urllib.request, zipfile
from pathlib import Path

from samanvay import __main__ as main, audit, cli, worker
from samanvay.web import app as webapp, auth, upload
from tests import synth_run
from tests.test_cli import caught
from tests.test_web import PW, Client, Server

SYNTH = synth_run.SYNTH


def multipart(files):
    b = "samanvay" + secrets.token_hex(8)
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="{n}"\r\n'
                    f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n" for n, data in files)
    return body + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def zip_bytes(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


class UploadJobsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        cls.dbp = str(cls.data / "app.db")
        c = auth.connect(cls.dbp)
        cls.uid = {n: auth.create_user(c, n, PW, r) for n, r in
                   [("officer1", "officer"), ("viewer1", "viewer"), ("outsider", "officer"), ("admin1", "admin")]}
        cls.priv = auth.create_project(c, "Synthetic upload", owner_id=cls.uid["officer1"])
        auth.add_member(c, cls.priv, cls.uid["viewer1"])
        cls.demo = auth.create_project(c, "Synthetic demo", visibility="public-demo")
        c.close()
        cls.srv = Server(webapp.create_app(cls.dbp))
        cls.c = {}
        for n in cls.uid:
            cls.c[n] = Client(cls.srv.base)
            assert cls.c[n].login(n)[0] == 200
        cls.anon = Client(cls.srv.base)
        # the package: synth_v1 zipped in a folder (planted.json / truth.json are skipped by the allow-list)
        pkg = zip_bytes([(f"synth_v1/{p.name}", p.read_bytes()) for p in sorted(SYNTH.iterdir()) if p.is_file()])
        st, out = cls.send("officer1", cls.priv, [("synth_v1.zip", pkg)])
        assert st == 202, out
        cls.job_id, cls.n_files = out["job_id"], out["files"]
        cls.queued = cls.get_job(cls.job_id)
        cls.result = worker.process_one(cls.dbp)
        cls.job = cls.get_job(cls.job_id)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    @classmethod
    def send(cls, who, project, files, method="POST"):
        body, ctype = multipart(files)
        cl = cls.c[who] if who else cls.anon
        h = {"Content-Type": ctype}
        if cl.cookie:
            h.update({"Cookie": cl.cookie, "X-CSRF-Token": cl.csrf})
        r = urllib.request.Request(f"{cls.srv.base}/api/projects/{project}/upload", data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    @classmethod
    def get_job(cls, jid, who="officer1"):
        st, _, body = cls.c[who].req("GET", f"/api/jobs/{jid}")
        return json.loads(body) if st == 200 else st

    def uploads(self, project=None):
        d = self.data / "uploads" / (project or self.priv)
        return sorted(p.relative_to(d) for p in d.rglob("*") if p.is_file()) if d.exists() else []

    # ---- the synth_v1 job ----
    def test_job_done_with_progress(self):
        self.assertEqual(self.queued["status"], "queued")
        self.assertEqual(self.n_files, 13)
        self.assertEqual(self.result, (self.job_id, "done"), self.job)
        j = self.job
        self.assertEqual((j["status"], j["progress"], j["error_code"]), ("done", 1.0, None))
        self.assertEqual((j["docs_done"], j["docs_total"]), (13, 13))
        self.assertTrue(all(d["role"] for d in j["documents"]))
        self.assertLessEqual(j["ttff_s"], j["total_s"])
        run_dir = self.data / "runs" / str(j["run_id"])
        self.assertTrue((run_dir / "findings.jsonl").is_file())
        self.assertTrue((run_dir / "input" / "synth_v1" / "02_schedule_B.pdf").is_file())  # evidence input
        self.assertFalse((run_dir / "input" / "synth_v1" / "planted.json").exists())
        st, _, body = self.c["viewer1"].req("GET", f"/api/findings?run={j['run_id']}")
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(body))
        st, _, body = self.c["officer1"].req("GET", f"/api/projects/{self.priv}/jobs")
        self.assertIn(self.job_id, [x["id"] for x in json.loads(body)])
        self.assertEqual(self.get_job(self.job_id, "outsider"), 404)
        self.assertEqual(self.anon.req("GET", f"/api/jobs/{self.job_id}")[0], 401)

    def test_two_jobs_queued_site_stays_up(self):
        """Two uploads queued at once are processed one after the other while the site keeps answering."""
        pkg = zip_bytes([(f"synth_v1/{p.name}", p.read_bytes()) for p in sorted(SYNTH.iterdir()) if p.is_file()])
        ids = [self.send("officer1", self.priv, [(f"pkg{i}.zip", pkg)])[1]["job_id"] for i in range(2)]
        self.assertEqual([self.get_job(j)["status"] for j in ids], ["queued", "queued"])
        # the worker as its own process, as deployed (forking from a thread of this test process can deadlock)
        import subprocess, sys
        w = subprocess.Popen([sys.executable, "-m", "samanvay", "worker", "--once", "--db", self.dbp],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             env={**os.environ, "SAMANVAY_WORKERS": "1"})
        slow, t_end = 0, time.time() + 600
        while w.poll() is None and time.time() < t_end:
            t0 = time.time()
            self.assertEqual(self.anon.req("GET", "/health")[0], 200)
            self.assertEqual(self.c["viewer1"].req("GET", f"/api/projects/{self.priv}/jobs")[0], 200)
            slow = max(slow, time.time() - t0)
            time.sleep(0.2)
        if w.poll() is None:
            w.kill()
        out = w.communicate()[0]
        self.assertEqual([self.get_job(j)["status"] for j in ids], ["done", "done"], out)
        self.assertLess(slow, 2.0)        # seconds for the slowest pair of requests during processing
        runs = [self.get_job(j)["run_id"] for j in ids]
        counts = [len((self.data / "runs" / str(r) / "findings.jsonl").read_text().splitlines()) for r in runs]
        self.assertEqual(counts[0], counts[1])   # same package, same findings

    def test_every_planted_defect_found(self):
        out = self.data / "runs" / str(self.job["run_id"]) / "findings.jsonl"
        f = [json.loads(l) for l in out.read_text().splitlines()]
        planted = json.loads((SYNTH / "planted.json").read_text())
        missed = [p["id"] + ":" + p["expected_rule"] for p in planted if not caught(p, f)]
        self.assertEqual(missed, [])

    # ---- rejected uploads ----
    def test_zip_slip_rejected(self):
        before = self.uploads()
        link = zipfile.ZipInfo("synth/link.pdf")
        link.external_attr = 0o120777 << 16  # symlink entry
        for entries in ([("../evil.pdf", b"%PDF-1.4")], [("a/../../evil.pdf", b"%PDF-1.4")],
                        [("/abs/evil.pdf", b"%PDF-1.4")], [("C:/evil.pdf", b"%PDF-1.4")], [(link, b"/etc/passwd")]):
            st, out = self.send("officer1", self.priv, [("pkg.zip", zip_bytes(entries))])
            self.assertEqual(st, 400, (entries, out))
        self.assertFalse(list(self.data.rglob("evil.pdf")))
        self.assertEqual(self.uploads(), before)  # nothing left behind

    def test_zip_bomb_and_oversize_rejected(self):
        st, out = self.send("officer1", self.priv, [("bomb.zip", zip_bytes([("bomb.pdf", b"\0" * 5_000_000)]))])
        self.assertEqual(st, 400, out)
        old = upload.MAX_FILE, upload.MAX_TOTAL
        try:
            upload.MAX_FILE = 1000
            self.assertEqual(self.send("officer1", self.priv, [("big.pdf", os.urandom(2000))])[0], 413)
            st, _ = self.send("officer1", self.priv, [("p.zip", zip_bytes([("big.pdf", os.urandom(2000))]))])
            self.assertEqual(st, 413)
            upload.MAX_FILE, upload.MAX_TOTAL = 10_000, 3000
            self.assertEqual(self.send("officer1", self.priv, [("a.pdf", os.urandom(2000)), ("b.pdf", os.urandom(2000))])[0], 413)
        finally:
            upload.MAX_FILE, upload.MAX_TOTAL = old
        for name in ("tool.exe", ".hidden.pdf", "noext"):
            self.assertEqual(self.send("officer1", self.priv, [(name, b"x")])[0], 400, name)
        self.assertEqual(self.send("officer1", self.priv, [("p.zip", zip_bytes([("readme.txt", b"x")]))])[0], 400)
        self.assertEqual(self.send("officer1", self.priv, [("p.zip", b"not a zip")])[0], 400)

    def test_upload_access(self):
        doc = [("a.pdf", b"%PDF-1.4 synthetic")]
        self.assertEqual(self.send(None, self.priv, doc)[0], 401)
        self.assertEqual(self.send("outsider", self.priv, doc)[0], 404)
        self.assertEqual(self.send("officer1", self.demo, doc)[0], 403)  # public demo is read-only
        self.assertEqual(self.send("admin1", self.demo, doc)[0], 403)

    # ---- worker failures never take the web down ----
    def run_failing(self, fake, **kw):
        st, out = self.send("viewer1", self.priv, [("one.pdf", (SYNTH / "04_schedule_D.pdf").read_bytes())])
        self.assertEqual(st, 202, out)
        real = cli.run
        cli.run = fake  # the forked child inherits the patched pipeline
        try:
            jid, status = worker.process_one(self.dbp, **kw)
        finally:
            cli.run = real
        self.assertEqual((jid, status), (out["job_id"], "failed"))
        self.assertEqual(self.anon.req("GET", "/health")[0], 200)  # web still up
        return self.get_job(jid)

    def test_worker_crash_marks_job_failed(self):
        j = self.run_failing(lambda *a, **k: os.kill(os.getpid(), signal.SIGKILL))
        self.assertEqual((j["status"], j["error_code"]), ("failed", "killed_signal_9"))

        def boom(*a, **k):
            raise MemoryError()
        j = self.run_failing(boom)
        self.assertEqual(j["error_code"], "MemoryError")

    def test_worker_timeout_marks_job_failed(self):
        t = time.time()
        j = self.run_failing(lambda *a, **k: time.sleep(60), timeout_s=1)
        self.assertEqual(j["error_code"], "timeout")
        self.assertLess(time.time() - t, 30)

    # ---- deletion ----
    def test_delete_project_data(self):
        c = auth.connect(self.dbp)
        pid = auth.create_project(c, "Synthetic to delete", owner_id=self.uid["officer1"])
        auth.add_member(c, pid, self.uid["viewer1"])
        fx = synth_run.build(c, pid)
        audit.append_review(c, fx["open"][0], "officer1", "ACCEPT")
        reviews = c.execute("SELECT COUNT(*) FROM review").fetchone()[0]
        c.close()
        run_dir = self.data / "runs" / str(fx["run"])
        (run_dir / "evidence").mkdir(parents=True)
        (run_dir / "evidence" / "crop.png").write_bytes(b"\x89PNG")
        st, out = self.send("officer1", pid, [("x.pdf", b"%PDF-1.4 synthetic")])
        self.assertEqual(st, 202)
        self.assertTrue(self.uploads(pid))
        url = f"/api/projects/{pid}/data"
        self.assertEqual(self.c["viewer1"].req("DELETE", url)[0], 403)
        self.assertEqual(self.c["outsider"].req("DELETE", url)[0], 404)
        self.assertEqual(self.c["officer1"].req("DELETE", url, csrf=False)[0], 403)  # CSRF
        st, _, body = self.c["officer1"].req("DELETE", url)
        self.assertEqual((st, json.loads(body)["deleted_runs"]), (200, 1))
        self.assertFalse(run_dir.exists())
        self.assertFalse((self.data / "uploads" / pid).exists())
        c = auth.connect(self.dbp)
        # a later run never takes a deleted finding's id, so the kept review row cannot attach to a new finding
        from samanvay import db
        r2 = db.insert_run(c, project_id=pid)
        f2 = db.insert_finding(c, run_id=r2, rule_id=c.execute("SELECT id FROM rule LIMIT 1").fetchone()[0],
                               status="PASS", message="x")
        self.assertGreater(f2, max(fx["open"]))
        self.assertGreater(r2, fx["run"])
        c.execute("DELETE FROM finding WHERE id=?", (f2,)); c.execute("DELETE FROM run WHERE id=?", (r2,)); c.commit()
        self.assertIsNone(c.execute("SELECT 1 FROM run WHERE project_id=?", (pid,)).fetchone())
        self.assertIsNone(c.execute("SELECT 1 FROM job WHERE project_id=?", (pid,)).fetchone())
        self.assertIsNone(c.execute("SELECT 1 FROM finding WHERE id=?", (fx["open"][0],)).fetchone())
        self.assertEqual(c.execute("SELECT COUNT(*) FROM review").fetchone()[0], reviews)  # the audit log stays
        self.assertTrue(audit.verify(c)[0])
        self.assertEqual(c.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        p2 = auth.create_project(c, "Synthetic purge", owner_id=self.uid["officer1"])
        c.close()
        (self.data / "uploads" / p2 / "t" / "files").mkdir(parents=True)
        self.assertEqual(main.main(["purge", "--project", p2, "--db", self.dbp]), 0)
        self.assertFalse((self.data / "uploads" / p2).exists())


if __name__ == "__main__":
    unittest.main()
