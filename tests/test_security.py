"""T-55 security tests (synthetic data only). Each control in docs/security.md names the test that proves it.

Every route from app.routes is checked: anonymous access is refused except /health, /api/login, static assets and
public-demo reads; members of one project get 404 on every route of another (IDOR); evidence ids and static paths
resist traversal; every unsafe route needs the session's CSRF token; oversize and chunked uploads are refused before
the body is read; zip-slip variants are rejected; a crafted vector-heavy PDF page is bounded by the per-page cap;
parallel wrong passwords cannot beat the login limit; every response carries the security headers.
Already covered elsewhere (not repeated): zip bomb ratio and per-file size (test_upload_jobs), worker memory/time caps
(test_upload_jobs), outbound guard (test_web), audit chain (test_audit), cookie flags (test_web)."""
import argparse, http.client, io, json, os, tempfile, time, unittest, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import pymupdf
from fastapi.routing import APIRoute

from samanvay import db, jobs, tables
from samanvay.web import app as webapp, auth, upload
from tests.test_web import PW, Client, Server

ROOT = Path(__file__).resolve().parents[1]
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# Every API route of the app. A new route fails test_route_inventory until it is added here and to the checks below.
ROUTES = {
    ("GET", "/health"), ("POST", "/api/login"), ("POST", "/api/logout"), ("GET", "/api/me"), ("GET", "/api/projects"),
    ("GET", "/api/runs"), ("GET", "/api/findings"), ("GET", "/api/coverage"), ("GET", "/api/runs/{run}/diff/{old}"), ("GET", "/api/runs/{run}/matrix"), ("GET", "/api/runs/{run}/meta"),
    ("GET", "/api/evidence/{finding_id}.png"), ("GET", "/api/evidence/{finding_id}/{n}.png"),
    ("GET", "/api/finding/{finding_id}"), ("GET", "/api/runs/{run}/export/{fmt}"), ("POST", "/api/review"),
    ("POST", "/api/review/bulk"), ("POST", "/api/projects/{project_id}/upload"), ("GET", "/api/jobs/{job_id}"),
    ("GET", "/api/projects/{project_id}/jobs"), ("DELETE", "/api/projects/{project_id}/data"), ("GET", "/"),
    ("POST", "/api/projects"), ("GET", "/api/projects/{project_id}/audit"),
}
PUBLIC = {"/health", "/api/login", "/"}  # plus /static/* and public-demo reads
NOT_PROJECT_SCOPED = PUBLIC | {"/api/me", "/api/logout", "/api/projects"}


def heavy_pdf(path, n=100):
    """One A4 page with n*n separately stroked rectangles: cheap to write, slow to analyse for tables."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((25, 30), "synthetic")
    w, h = 555 / n, 800 / n
    ops = "".join(f"{20 + i * w:.2f} {20 + j * h:.2f} {w:.2f} {h:.2f} re S\n" for i in range(n) for j in range(n))
    xref = page.get_contents()[0]
    doc.update_stream(xref, doc.xref_stream(xref) + b"\n0.5 w\n" + ops.encode())
    doc.save(path, deflate=True)
    doc.close()


def zip_of(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries:
            z.writestr(name, data)
    return buf.getvalue()


class SecurityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name)
        cls.dbp = str(cls.data / "app.db")
        c = auth.connect(cls.dbp)
        cls.uid = {n: auth.create_user(c, n, PW, r) for n, r in
                   [("officer1", "officer"), ("viewer1", "viewer"), ("officer2", "officer"), ("admin1", "admin")]}
        db.insert_rule(c, id="SYN-1", family="structures", version="1", title="Synthetic rule")
        projects = {"a": auth.create_project(c, "Synthetic A", owner_id=cls.uid["officer1"]),
                    "b": auth.create_project(c, "Synthetic B", owner_id=cls.uid["officer2"]),
                    "demo": auth.create_project(c, "Synthetic demo", visibility="public-demo")}
        auth.add_member(c, projects["a"], cls.uid["viewer1"])
        cls.ids = {}
        for k, pid in projects.items():
            run, old = db.insert_run(c, project_id=pid), db.insert_run(c, project_id=pid)
            f = db.insert_finding(c, run_id=run, rule_id="SYN-1", status="FINDING", severity="Major", confidence=0.9,
                                  message=f"Synthetic finding {k}")
            ev = cls.data / "runs" / str(run) / "evidence"
            ev.mkdir(parents=True)
            (ev / f"{f}.png").write_bytes(b"\x89PNG\r\n\x1a\nsynthetic")
            (ev / f"{f}.json").write_text(json.dumps({"finding_id": f, "items": [{"n": 1, "kind": "crop", "png": f"{f}.png"}]}))
            cls.ids[k] = {"project_id": pid, "project": pid, "run": run, "old": old, "finding_id": f, "n": 1, "fmt": "csv",
                          "job_id": jobs.create(c, pid, cls.data / "uploads" / pid / "x" / "files")}
        # a manifest that points outside the evidence folder (defence in depth: it must never be served)
        cls.f_evil = db.insert_finding(c, run_id=cls.ids["a"]["run"], rule_id="SYN-1", status="FINDING", severity="Minor",
                                       message="Synthetic poisoned manifest")
        (cls.data / "runs" / str(cls.ids["a"]["run"]) / "evidence" / f"{cls.f_evil}.json").write_text(json.dumps(
            {"finding_id": cls.f_evil, "items": [{"n": 1, "kind": "crop", "png": "../../../app.db"}]}))
        c.commit()
        c.close()
        cls.app = webapp.create_app(cls.dbp)
        cls.srv = Server(cls.app)
        cls.anon = Client(cls.srv.base)
        cls.c = {}
        for n in cls.uid:
            cls.c[n] = Client(cls.srv.base)
            assert cls.c[n].login(n)[0] == 200

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    # ---- helpers ----
    def routes(self):
        return [(m, r) for r in self.app.routes if isinstance(r, APIRoute) for m in sorted(r.methods)]

    def url(self, route, ids):
        q = "&".join(f"{p.name}={ids[p.name]}" for p in route.dependant.query_params if p.field_info.is_required())
        return route.path.format(**ids) + ("?" + q if q else "")

    def body(self, route, ids):
        return {"/api/review": {"finding_id": ids["finding_id"], "verdict": "ACCEPT"},
                "/api/review/bulk": {"finding_ids": [ids["finding_id"]], "verdict": "ACCEPT"},
                "/api/login": {"username": "nobody", "password": "wrong password"},
                "/api/projects": {"name": "Synthetic new"}}.get(route.path, {})

    def call(self, client, method, route, ids, **kw):
        return client.req(method, self.url(route, ids), self.body(route, ids) if method in UNSAFE else None, **kw)

    def reviews(self):
        c = auth.connect(self.dbp)
        try:
            return c.execute("SELECT (SELECT COUNT(*) FROM review) + (SELECT COUNT(*) FROM sandbox_review)").fetchone()[0]
        finally:
            c.close()

    # ---- route inventory ----
    def test_route_inventory(self):
        self.assertEqual({(m, r.path) for m, r in self.routes()}, ROUTES)
        self.assertIn("/static", [getattr(r, "path", "") for r in self.app.routes])

    # ---- unauthenticated access ----
    def test_anonymous_refused_on_every_route(self):
        for m, r in self.routes():
            if r.path in PUBLIC:
                continue
            st, _, body = self.call(self.anon, m, r, self.ids["a"])
            if (m, r.path) == ("GET", "/api/projects"):  # lists public demos only
                self.assertEqual((st, [p["id"] for p in json.loads(body)]), (200, [self.ids["demo"]["project_id"]]))
            else:
                self.assertEqual(st, 401, (m, r.path))
        self.assertEqual(self.anon.req("GET", "/health")[0], 200)
        self.assertEqual(self.anon.req("GET", "/")[0], 200)
        self.assertEqual(self.anon.req("GET", "/static/app.js")[0], 200)

    def test_public_demo_readable_never_writable_anonymously(self):
        for m, r in self.routes():
            if r.path in NOT_PROJECT_SCOPED:
                continue
            st = self.call(self.anon, m, r, self.ids["demo"])[0]
            self.assertEqual(st, 401 if m in UNSAFE else 200, (m, r.path))
        self.assertEqual(self.reviews(), 0)

    # ---- cross-project access (IDOR) ----
    def test_cross_project_idor_every_route(self):
        before = self.reviews()
        for who, other in (("officer2", "a"), ("viewer1", "b"), ("officer1", "b")):
            for m, r in self.routes():
                if r.path in NOT_PROJECT_SCOPED:
                    continue
                st, _, body = self.call(self.c[who], m, r, self.ids[other])
                self.assertEqual(st, 404, (who, m, r.path, body[:100]))
        self.assertEqual(self.reviews(), before)
        self.assertTrue((self.data / "runs" / str(self.ids["a"]["run"]) / "evidence").is_dir())
        st, _, body = self.c["officer2"].req("GET", "/api/projects")
        self.assertNotIn(self.ids["a"]["project_id"], [p["id"] for p in json.loads(body)])

    def test_cross_project_mixed_ids(self):
        a, b = self.ids["a"], self.ids["b"]
        self.assertEqual(self.c["officer1"].req("GET", f"/api/runs/{a['run']}/diff/{b['run']}")[0], 404)
        self.assertEqual(self.c["admin1"].req("GET", f"/api/runs/{a['run']}/diff/{b['run']}")[0], 400)
        before = self.reviews()
        st = self.c["officer1"].req("POST", "/api/review/bulk", {"finding_ids": [a["finding_id"], b["finding_id"]]})[0]
        self.assertEqual(st, 404)
        self.assertEqual(self.reviews(), before)  # all access checks run before the first write
        # a member who is not the owner cannot delete the project's data
        self.assertEqual(self.c["viewer1"].req("DELETE", f"/api/projects/{a['project_id']}/data")[0], 403)
        self.assertTrue((self.data / "runs" / str(a["run"]) / "evidence" / f"{a['finding_id']}.png").is_file())

    # ---- path traversal ----
    def test_path_traversal(self):
        f, run = self.ids["a"]["finding_id"], self.ids["a"]["run"]
        evil = ["/api/evidence/..%2F..%2Fapp.db.png", "/api/evidence/../../app.db.png", f"/api/evidence/{f}/..%2F..%2F1.png",
                f"/api/evidence/{f}/%2e%2e.png", "/api/evidence/-1.png", f"/api/evidence/{f}/-1.png",
                f"/api/evidence/{f}/1e3.png", f"/api/evidence/{f}%00.png", f"/api/finding/{f}%2F..%2F..",
                f"/api/runs/{run}/export/..%2F..%2Fapp.db", f"/api/runs/{run}/export/csv%00",
                "/static/../app.db", "/static/..%2F..%2F..%2Fapp.db", "/static/%2e%2e/%2e%2e/web/app.py",
                f"/api/evidence/{self.f_evil}/1.png", f"/api/evidence/{self.f_evil}.png"]
        for path in evil:
            st, _, body = self.c["admin1"].req("GET", path)
            self.assertIn(st, (400, 404, 405, 422), path)
            self.assertNotIn(b"SQLite format", body, path)
            self.assertNotIn(b"def create_app", body, path)
        st, hd, _ = self.c["officer1"].req("GET", f"/api/evidence/{f}/1.png")  # the honest path still works
        self.assertEqual((st, hd["Content-Type"]), (200, "image/png"))

    # ---- CSRF ----
    def test_csrf_on_every_unsafe_route(self):
        me, other = self.c["officer1"], self.c["viewer1"]
        before = self.reviews()
        unsafe = [(m, r) for m, r in self.routes() if m in UNSAFE and r.path != "/api/login"]
        self.assertEqual(len(unsafe), 6)
        for m, r in unsafe:
            for hdr in ({}, {"X-CSRF-Token": "wrong"}, {"X-CSRF-Token": other.csrf}):  # another session's token
                st, _, body = self.call(me, m, r, self.ids["a"], csrf=False, headers=hdr)
                self.assertEqual(st, 403, (m, r.path, hdr))
        self.assertEqual(self.reviews(), before)
        self.assertEqual(me.req("GET", "/api/me")[0], 200)  # logout without a token did not end the session
        self.assertTrue((self.data / "runs" / str(self.ids["a"]["run"])).is_dir())

    def test_login_rejects_cross_site_form_posts(self):
        # browsers send form posts cross-site without a preflight; login accepts JSON only
        for ctype in ("application/x-www-form-urlencoded", "text/plain", "multipart/form-data; boundary=x"):
            st, _, _ = self.anon.req("POST", "/api/login", {"username": "officer1", "password": PW},
                                     headers={"Content-Type": ctype})
            self.assertEqual(st, 422, ctype)

    # ---- upload size and zip-slip ----
    def raw_upload(self, who, headers, body=b"", chunked=False):
        cl = self.c[who]
        conn = http.client.HTTPConnection(self.srv.base.split("//")[1], timeout=10)
        try:
            conn.putrequest("POST", f"/api/projects/{self.ids['a']['project_id']}/upload")
            for k, v in {"Cookie": cl.cookie, "X-CSRF-Token": cl.csrf, "Content-Type": "multipart/form-data; boundary=x",
                         **headers}.items():
                conn.putheader(k, v)
            conn.endheaders()
            if chunked:
                conn.send(b"%x\r\n%s\r\n" % (len(body), body))  # body left open: the server must answer early
            r = conn.getresponse()
            return r.status
        finally:
            conn.close()

    def test_oversize_upload_refused_before_reading(self):
        t = time.monotonic()
        st = self.raw_upload("officer1", {"Content-Length": str(upload.MAX_TOTAL + upload.CHUNK + 1)})  # no body sent
        self.assertEqual(st, 413)
        self.assertLess(time.monotonic() - t, 5)
        # no length declared (chunked, never finished): bytes are counted as they arrive, refused past the cap
        part = b'--x\r\nContent-Disposition: form-data; name="files"; filename="a.pdf"\r\n\r\n'
        with mock.patch.object(upload, "MAX_TOTAL", 1000):
            st = self.raw_upload("officer1", {"Transfer-Encoding": "chunked"}, part + b"x" * (upload.CHUNK + 2000), chunked=True)
        self.assertEqual(st, 413)
        self.assertEqual(list((self.data / "uploads" / self.ids["a"]["project_id"]).glob("*/files/*")), [])

    def test_caddy_limits_request_bodies(self):
        caddy = (ROOT / "deploy" / "Caddyfile").read_text()
        self.assertIn("max_size 1500MB", caddy)
        self.assertIn("max_size 10MB", caddy)

    def test_zip_slip_variants(self):
        bad = ["..\\evil.pdf", "a\\..\\..\\evil.pdf", "./../evil.pdf", "C:\\evil.pdf", "c:evil.pdf", "/etc/evil.pdf",
               "a/b/../../../evil.pdf", "\\\\server\\share\\evil.pdf"]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out" / "files"
            dest.mkdir(parents=True)
            for name in bad:
                z = Path(tmp) / "p.zip"
                z.write_bytes(zip_of([("ok.pdf", b"%PDF-1.4 synthetic"), (name, b"%PDF-1.4 synthetic")]))
                with self.assertRaises(upload.Reject, msg=name) as e:
                    upload.extract_zip(z, dest)
                self.assertEqual(e.exception.status, 400)
            self.assertEqual([p.name for p in Path(tmp).rglob("*.pdf")], [])  # checked before anything is written
            # only allow-listed types are written; a nested zip is refused (its documents would silently go unchecked)
            z.write_bytes(zip_of([("run.sh", b"echo"), ("a/d.pdf", b"%PDF")]))
            self.assertEqual(upload.extract_zip(z, dest), ["a/d.pdf"])
            z.write_bytes(zip_of([("inner.zip", zip_of([("x.pdf", b"%PDF")])), ("a/d.pdf", b"%PDF")]))
            with self.assertRaises(upload.Reject) as e:
                upload.extract_zip(z, dest)
            self.assertEqual(e.exception.status, 400)
            # total expanded size is capped across members
            with mock.patch.object(upload, "MAX_UNZIPPED", 3000):
                z.write_bytes(zip_of([(f"{i}.pdf", os.urandom(1000)) for i in range(4)]))
                with self.assertRaises(upload.Reject) as e:
                    upload.extract_zip(z, dest)
                self.assertEqual(e.exception.status, 413)

    # ---- parser time cap ----
    def test_parser_time_cap_on_heavy_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = str(Path(tmp) / "heavy.pdf")
            heavy_pdf(pdf)
            # hard cap (forked child, SIGKILL at the deadline): a tight bound however long one C call runs
            t = time.monotonic()
            tabs, st = tables.extract_tables(pdf, page_cap=0.1, hard_cap=True)
            took = time.monotonic() - t
            self.assertEqual((st["pages"], st["timeouts"], tabs), (1, 1, []), (st, took))  # the page needed > 0.1 s
            self.assertLess(took, 1.0)
            # soft cap (SIGALRM, the pipeline default): fires only between C calls, so it may overrun by one long
            # call (docs/security.md, residual risks; the worker's 20-minute job cap is the backstop). It never raises.
            tabs, st = tables.extract_tables(pdf, page_cap=0.1, hard_cap=False)
            self.assertEqual((st["pages"], tabs), (1, []))
            # the second-opinion parser is capped too, and its timeout never escapes extract_tables
            one = [((20, 20, 100, 100), [["a", "b"], ["1", "2"]], [(20, 20, 100, 60), (20, 60, 100, 100)])]
            with mock.patch.object(tables, "_mu_tables", lambda doc, pno: one):
                t = time.monotonic()
                tabs, st = tables.extract_tables(pdf, page_cap=0.1, stitch=False)
                self.assertLess(time.monotonic() - t, 3.0)
            self.assertEqual((len(tabs), tabs[0].reason), (1, "second_opinion_unavailable"))


class LoginLimitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        dbp = str(Path(self.tmp.name) / "app.db")
        c = auth.connect(dbp)
        auth.create_user(c, "officer1", PW, "officer")
        c.close()
        self.srv = Server(webapp.create_app(dbp))

    def tearDown(self):
        self.srv.stop()
        self.tmp.cleanup()

    def login(self, user, pw):
        return Client(self.srv.base).login(user, pw)[0]

    def test_parallel_guesses_cannot_beat_the_limit(self):
        with ThreadPoolExecutor(12) as ex:
            got = list(ex.map(lambda i: self.login("officer1", f"wrong-{i:04d}-pw"), range(12)))
        self.assertEqual((got.count(401), got.count(429)), (webapp.LOGIN_LIMIT, 12 - webapp.LOGIN_LIMIT))

    def test_limit_is_per_client_across_usernames_and_resets(self):
        with mock.patch.object(webapp, "LOGIN_WINDOW_S", 1.0):
            a = Client(self.srv.base).req("POST", "/api/login", {"username": "officer1", "password": "wrong password"})
            b = Client(self.srv.base).req("POST", "/api/login", {"username": "ghost", "password": "wrong password"})
            self.assertEqual((a[0], a[2]), (b[0], b[2]))  # unknown user and wrong password look the same
            for i in range(webapp.LOGIN_LIMIT - 2):
                self.assertEqual(self.login(f"user{i}", "wrong password"), 401)
            self.assertEqual(self.login("officer1", PW), 429)  # spraying usernames uses up the same budget
            time.sleep(1.1)
            self.assertEqual(self.login("officer1", PW), 200)


class HeadersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dbp = str(Path(cls.tmp.name) / "app.db")
        with mock.patch("uvicorn.run") as run:  # the production server settings of `samanvay serve`
            webapp.cli(argparse.Namespace(db=cls.dbp, host="127.0.0.1", port=0))
        cls.serve_kw = run.call_args.kwargs
        cls.app = webapp.create_app(cls.dbp)

        def boom():
            raise RuntimeError("synthetic failure with /secret/path")
        cls.app.add_api_route("/api/boom", boom)
        cls.srv = Server(cls.app, server_header=cls.serve_kw["server_header"])
        cls.anon = Client(cls.srv.base)

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def test_headers_on_every_kind_of_response(self):
        cases = [("GET", "/", 200), ("GET", "/static/app.js", 200), ("GET", "/health", 200), ("GET", "/api/projects", 200),
                 ("GET", "/api/me", 401), ("GET", "/api/nope", 404), ("GET", "/static/nope.js", 404),
                 ("POST", "/api/review", 401), ("POST", "/api/login", 422), ("GET", "/api/boom", 500)]
        for m, path, want in cases:
            st, hd, body = self.anon.req(m, path, {} if m == "POST" else None)
            self.assertEqual(st, want, path)
            csp = hd["Content-Security-Policy"] or ""
            for part in ("default-src 'self'", "frame-ancestors 'none'", "base-uri 'none'", "form-action 'self'"):
                self.assertIn(part, csp, path)
            self.assertNotIn("unsafe-inline", csp)
            self.assertNotIn("unsafe-eval", csp)
            self.assertEqual(hd["X-Frame-Options"], "DENY", path)
            self.assertEqual(hd["X-Content-Type-Options"], "nosniff", path)
            self.assertEqual(hd["Referrer-Policy"], "no-referrer", path)
            self.assertIn("noindex", hd["X-Robots-Tag"], path)
            self.assertIsNone(hd["Server"], path)
            self.assertIsNone(hd["Strict-Transport-Security"], path)  # plain http: no HSTS
            if path.startswith("/api/"):
                self.assertEqual(hd["Cache-Control"], "no-store", path)
            if want == 500:
                self.assertEqual(json.loads(body), {"detail": "internal error"})  # no stack trace or paths

    def test_hsts_behind_https_proxy(self):
        st, hd, _ = self.anon.req("GET", "/health", headers={"X-Forwarded-Proto": "https"})
        self.assertIn("max-age=31536000", hd["Strict-Transport-Security"])
        caddy = (ROOT / "deploy" / "Caddyfile").read_text()
        for line in ("Strict-Transport-Security", "-Server", "X-Robots-Tag"):
            self.assertIn(line, caddy)

    def test_production_server_settings(self):
        kw = self.serve_kw
        self.assertIs(kw["server_header"], False)
        self.assertTrue(kw["proxy_headers"])
        self.assertEqual(kw["forwarded_allow_ips"], os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"))
        dockerfile = (ROOT / "deploy" / "Dockerfile").read_text()
        self.assertRegex(dockerfile, r"(?m)^USER app$")
        self.assertIn("--only-binary=:all: --no-deps -r requirements.txt", dockerfile)


class PurgeTest(unittest.TestCase):
    def test_purge_leaves_no_text_in_the_database_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = auth.connect(str(Path(tmp) / "app.db"))
            try:
                pid = auth.create_project(c, "Synthetic purge")
                db.insert_rule(c, id="SYN-1", family="structures", version="1", title="Synthetic rule")
                run = db.insert_run(c, project_id=pid)
                for i in range(50):
                    db.insert_finding(c, run_id=run, rule_id="SYN-1", status="FINDING", severity="Minor",
                                      message=f"SYNTHMARKER-{i} synthetic value")
                c.commit()
                c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self.assertEqual(jobs.delete_project_data(c, Path(tmp), pid)["deleted_runs"], 1)
            finally:
                c.close()
            left = sum(f.read_bytes().count(b"SYNTHMARKER") for f in Path(tmp).glob("app.db*"))
            self.assertEqual(left, 0)  # not even in free pages or the WAL file


class DependencyPinTest(unittest.TestCase):
    def test_every_requirement_hash_pinned(self):
        text = (ROOT / "requirements.txt").read_text().replace("\\\n", " ")
        reqs = [l.split("#")[0].strip() for l in text.splitlines() if l.split("#")[0].strip()]
        self.assertGreater(len(reqs), 6)
        for line in reqs:
            self.assertRegex(line, r"^[A-Za-z0-9._-]+==[^ ]+( +--hash=sha256:[0-9a-f]{64})+$", line)
        notice = (ROOT / "NOTICE").read_text()
        for line in reqs:
            name, version = line.split()[0].split("==")
            self.assertIn(f"{name} {version}", notice.lower(), name)


if __name__ == "__main__":
    unittest.main()
