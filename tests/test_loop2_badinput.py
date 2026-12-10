"""Loop 2 (P): bad input gives a plain reason, never a crash. Every bad file is built here: an encrypted PDF, a
truncated PDF, an image-only (scanned) PDF, damaged .xlsx / .pptx; the CLI (`python -m samanvay run`) and the
upload -> worker job path. Synthetic data only; one extractor process."""
import json, os, shutil, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path

import pymupdf

from samanvay import ingest, worker
from samanvay.web import app as webapp, auth, upload
from tests.test_upload_jobs import multipart, zip_bytes
from tests.test_web import PW, Client, Server  # noqa: F401  (PW: the Client's default password)

ROOT = Path(__file__).resolve().parent.parent
SYNTH = ROOT / "tests" / "fixtures" / "synth_v1"
GOOD = SYNTH / "01_schedule_A.pdf"
ENV = {**os.environ, "SAMANVAY_WORKERS": "1"}


def text_pdf():
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Synthetic text page " * 20)
    return d.tobytes()


def bad_files(folder):
    """{name: expected reason} of bad documents written into folder."""
    folder.mkdir(parents=True, exist_ok=True)
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Synthetic locked text " * 20)
    d.save(str(folder / "locked.pdf"), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    good = text_pdf()
    (folder / "truncated.pdf").write_bytes(good[:len(good) // 3])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 160), False)
    pix.set_rect(pix.irect, (200, 200, 200))
    d = pymupdf.open()
    for _ in range(2):
        pg = d.new_page()
        pg.insert_image(pg.rect, pixmap=pix)
    d.save(str(folder / "scan.pdf"))
    (folder / "damaged.xlsx").write_bytes(b"PK\x03\x04 not really a workbook")
    (folder / "damaged.pptx").write_bytes(b"PK\x03\x04 not really a deck")
    return {"locked.pdf": ingest.PASSWORD, "truncated.pdf": ingest.DAMAGED, "scan.pdf": ingest.SCAN,
            "damaged.xlsx": ingest.DAMAGED, "damaged.pptx": ingest.DAMAGED}


def samanvay_run(folder, dbp):
    return subprocess.run([sys.executable, "-m", "samanvay", "run", str(folder), "--db", str(dbp), "--workers", "1"],
                          cwd=ROOT, env=ENV, capture_output=True, text=True, timeout=600)


class DetectTest(unittest.TestCase):
    def test_reasons(self):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            for name, why in bad_files(t).items():
                info = ingest.detect(t / name)
                self.assertEqual(info["reason"], why, name)
                if why != ingest.SCAN:
                    self.assertEqual((info["role"], info["pages"]), ("UNKNOWN", []), name)
            self.assertEqual([p["kind"] for p in ingest.detect(t / "scan.pdf")["pages"]], ["raster"] * 2)
            (t / "enc.xlsx").write_bytes(b"\xd0\xcf\x11\xe0" + b"\0" * 600)   # an encrypted workbook is an OLE file
            self.assertEqual(ingest.detect(t / "enc.xlsx")["reason"], ingest.PASSWORD)
            (t / "old.xls").write_bytes(b"\xd0\xcf\x11\xe0" + b"\0" * 600)
            self.assertIn(".xls", ingest.detect(t / "old.xls")["reason"])
        for name in ("01_schedule_A.pdf", "11_cost_estimate.xlsx", "13_alignment.kmz"):   # controls: read
            info = ingest.detect(SYNTH / name)
            self.assertIsNone(info["reason"], name)
            self.assertNotEqual(info["role"], "UNKNOWN", name)


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.t = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_mixed_package_checks_the_good_documents(self):
        pkg = self.t / "mixed"
        bad = bad_files(pkg)
        shutil.copy(GOOD, pkg / GOOD.name)
        r = samanvay_run(pkg, self.t / "mixed.db")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        for name, why in bad.items():
            self.assertIn(f"not read: {name} ({why})", r.stdout)
        self.assertNotIn(f"not read: {GOOD.name}", r.stdout)
        c = sqlite3.connect(self.t / "mixed.db")
        tm = json.loads(c.execute("SELECT timings_json FROM run").fetchone()[0])
        self.assertEqual(tm["unreadable_docs"], bad)
        role, facts = c.execute("SELECT d.role, COUNT(f.id) FROM document d JOIN extract x ON x.doc_id=d.id "
                                "JOIN fact f ON f.extract_id=x.id WHERE d.rel_path=?", (GOOD.name,)).fetchone()
        self.assertEqual(role, "SCHEDULE_A")
        self.assertGreater(facts, 0)
        c.close()
        out = Path(r.stdout.strip().splitlines()[-1].split("out=")[1])
        f = [json.loads(l) for l in (out / "findings.jsonl").read_text().splitlines()]
        c41 = [x for x in f if x["rule_id"] == "C41" and x["status"] == "FINDING"]
        self.assertEqual(len(c41), 1)   # the scan's pages reach the officer through the coverage rule
        self.assertEqual(sorted(l["page"] for l in c41[0]["locations"]), [1, 2])

    def test_empty_and_unreadable_folders_fail_cleanly(self):
        empty = self.t / "empty"
        empty.mkdir()
        (empty / "readme.txt").write_text("not a document")
        unread = self.t / "unread"
        bad_files(unread)
        (unread / "scan.pdf").unlink()
        (unread / "notes.txt").write_text("not a document")
        dbp = self.t / "fail.db"
        for folder, words in ((empty, "no PDF, Excel"), (unread, "no readable document")):
            r = samanvay_run(folder, dbp)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn(words, r.stderr)
            self.assertIn("Nothing was checked", r.stderr)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("locked.pdf (password-protected)", r.stderr)
        if dbp.exists():   # no run is left to be shown as a normal run
            c = sqlite3.connect(dbp)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM run").fetchone()[0], 0)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM document").fetchone()[0], 0)
            c.close()


class UploadJobTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        cls.dbp = str(cls.data / "app.db")
        c = auth.connect(cls.dbp)
        uid = auth.create_user(c, "officer1", PW, "officer")
        cls.pid = auth.create_project(c, "Synthetic bad input", owner_id=uid)
        c.close()
        cls.srv = Server(webapp.create_app(cls.dbp))
        cls.cl = Client(cls.srv.base)
        assert cls.cl.login("officer1")[0] == 200
        cls.bad = bad_files(cls.data / "bad")

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def send(self, files):
        import urllib.error, urllib.request
        body, ctype = multipart(files)
        h = {"Content-Type": ctype, "Cookie": self.cl.cookie, "X-CSRF-Token": self.cl.csrf}
        r = urllib.request.Request(f"{self.srv.base}/api/projects/{self.pid}/upload", data=body, method="POST", headers=h)
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def job(self, jid):
        st, _, body = self.cl.req("GET", f"/api/jobs/{jid}")
        self.assertEqual(st, 200)
        return json.loads(body)

    def uploads(self):
        d = self.data / "uploads" / self.pid
        return sorted(p for p in d.rglob("*") if p.is_file()) if d.exists() else []

    def assert_refused(self, files, status, words):
        before = self.uploads()
        st, out = self.send(files)
        self.assertEqual(st, status, out)
        self.assertIn(words, out["detail"])
        self.assertNotIn("Traceback", json.dumps(out))
        self.assertEqual(self.uploads(), before)   # nothing kept, no job queued

    def test_oversize_file(self):
        old = upload.MAX_FILE
        upload.MAX_FILE = 1000
        try:
            self.assert_refused([("big.pdf", os.urandom(2000))], 413, "big.pdf is too large")
            self.assert_refused([("p.zip", zip_bytes([("big.pdf", os.urandom(2000))]))], 413, "big.pdf is too large")
        finally:
            upload.MAX_FILE = old

    def test_zip_traversal_nested_and_empty(self):
        self.assert_refused([("p.zip", zip_bytes([("../evil.pdf", b"%PDF-1.4")]))], 400, "unsafe path")
        inner = zip_bytes([("x.pdf", text_pdf())])
        self.assert_refused([("p.zip", zip_bytes([("a.pdf", text_pdf()), ("more/inner.zip", inner)]))], 400,
                            "zip inside the zip")
        self.assert_refused([("p.zip", zip_bytes([("readme.txt", b"x")]))], 400, "no supported documents")
        self.assert_refused([("p.zip", zip_bytes([]))], 400, "no supported documents")
        # control: a macOS resource-fork copy of a zip is not a nested package
        st, out = self.send([("p.zip", zip_bytes([("a.pdf", text_pdf()), ("__MACOSX/._a.zip", b"x")]))])
        self.assertEqual((st, out.get("files")), (202, 1), out)
        c = auth.connect(self.dbp)
        c.execute("UPDATE job SET status='done' WHERE id=?", (out["job_id"],))   # not run here
        c.commit()
        c.close()

    def test_job_with_no_readable_document_fails_plainly(self):
        files = [(n, (self.data / "bad" / n).read_bytes()) for n in ("locked.pdf", "truncated.pdf", "damaged.xlsx")]
        st, out = self.send(files)
        self.assertEqual(st, 202, out)
        self.assertEqual(worker.process_one(self.dbp), (out["job_id"], "failed"))
        j = self.job(out["job_id"])
        self.assertEqual((j["status"], j["error_code"], j["run_id"]), ("failed", "no_readable_documents", None))
        self.assertIn("nothing was checked", j["error"])
        for n in ("locked.pdf (password-protected)", "truncated.pdf (file is damaged)", "damaged.xlsx (file is damaged)"):
            self.assertIn(n, j["error"])
        self.assertNotIn("Traceback", j["error"])
        c = auth.connect(self.dbp)
        self.assertIsNone(c.execute("SELECT 1 FROM run WHERE project_id=?", (self.pid,)).fetchone())
        c.close()

    def test_job_with_some_bad_documents_checks_the_rest(self):
        files = [(GOOD.name, GOOD.read_bytes())] + [(n, (self.data / "bad" / n).read_bytes()) for n in self.bad]
        st, out = self.send(files)
        self.assertEqual(st, 202, out)
        self.assertEqual(worker.process_one(self.dbp), (out["job_id"], "done"))
        j = self.job(out["job_id"])
        self.assertIsNone(j["error"])
        self.assertTrue(j["stage"].startswith("done; not read: "), j["stage"])
        for n, why in self.bad.items():
            self.assertIn(f"{n} ({why})", j["stage"])
        notes = {d["rel_path"]: d.get("note") for d in j["documents"]}
        self.assertEqual(notes, {GOOD.name: None, **self.bad})
        self.assertTrue((self.data / "runs" / str(j["run_id"]) / "findings.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
