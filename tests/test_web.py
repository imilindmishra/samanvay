"""T-28 web app: auth, CSRF, roles, membership, security headers, outbound guard (synthetic data only)."""
import json, socket, tempfile, threading, time, unittest, urllib.error, urllib.request
from pathlib import Path

import uvicorn

from samanvay import LABEL, audit, db, netguard
from samanvay.web import app as webapp, auth

PW = "correct horse battery"


class Server:
    """Real uvicorn on a loopback socket in a thread; a tiny client that keeps its own cookie."""

    def __init__(self, app, **config):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.base = "http://127.0.0.1:%d" % self.sock.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning", **config))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                break
            time.sleep(0.02)

    def stop(self):
        self.server.should_exit = True
        self.thread.join(5)
        self.sock.close()


class Client:
    def __init__(self, base):
        self.base, self.cookie, self.csrf = base, None, None

    def req(self, method, path, body=None, csrf=True, headers=None):
        h = {"Content-Type": "application/json", **(headers or {})}
        if self.cookie:
            h["Cookie"] = self.cookie
        if csrf and self.csrf and method != "GET":
            h["X-CSRF-Token"] = self.csrf
        r = urllib.request.Request(self.base + path, method=method, headers=h,
                                   data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def login(self, user, pw=PW):
        st, hd, body = self.req("POST", "/api/login", {"username": user, "password": pw})
        if st == 200:
            self.cookie = hd["Set-Cookie"].split(";")[0]
            self.csrf = json.loads(body)["csrf"]
        return st, hd


class WebTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dbp = str(Path(cls.tmp.name) / "app.db")
        c = auth.connect(cls.dbp)
        cls.uid = {n: auth.create_user(c, n, PW, r) for n, r in
                   [("officer1", "officer"), ("viewer1", "viewer"), ("outsider", "officer"), ("admin1", "admin")]}
        cls.priv = auth.create_project(c, "Synthetic private", owner_id=cls.uid["officer1"])
        auth.add_member(c, cls.priv, cls.uid["viewer1"])
        cls.demo = auth.create_project(c, "Synthetic demo", visibility="public-demo")
        db.insert_rule(c, id="SYN-1", family="structures", version="1", title="Synthetic rule")
        cls.run_priv = db.insert_run(c, project_id=cls.priv)
        cls.run_demo = db.insert_run(c, project_id=cls.demo)
        cls.f_priv = db.insert_finding(c, run_id=cls.run_priv, rule_id="SYN-1", status="FINDING", severity="Major",
                                       confidence=0.9, message="Synthetic mismatch")
        db.insert_finding(c, run_id=cls.run_priv, rule_id="SYN-1", status="FINDING", severity="Critical",
                          confidence=0.5, message="Synthetic critical")
        cls.f_demo = db.insert_finding(c, run_id=cls.run_demo, rule_id="SYN-1", status="FINDING", severity="Minor",
                                       confidence=0.8, message="Synthetic demo finding")
        db.insert_rule(c, id="C08", family="cross-param", version="1", title="Package parameters")
        for role, v, txt in (("SCHEDULE_D", 100, "design speed 100 km/h"), ("MAIN_REPORT", 80, "design speed 80 km/h")):
            d = db.insert_document(c, run_id=cls.run_priv, sha256="-", rel_path=f"{role}.pdf", role=role)
            db.add_fact(c, d, "param", "design_speed_kmph", v, page=2, unit="km/h", text=txt, source_role=role)
        cls.f_mx = db.insert_finding(c, run_id=cls.run_priv, rule_id="C08", status="FINDING", severity="Major",
                                     confidence=1, message="Design speed 80 km/h in MAIN_REPORT differs",
                                     fingerprint="C08|design_speed:design_speed@MAIN_REPORT|-")
        c.commit()
        png = Path(cls.tmp.name) / "runs" / str(cls.run_priv) / "evidence" / f"{cls.f_priv}.png"
        png.parent.mkdir(parents=True)
        png.write_bytes(b"\x89PNG\r\n\x1a\n")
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

    def private_routes(self):
        return [f"/api/runs?project={self.priv}", f"/api/findings?run={self.run_priv}",
                f"/api/coverage?run={self.run_priv}", f"/api/evidence/{self.f_priv}.png",
                f"/api/runs/{self.run_priv}/matrix", f"/api/runs/{self.run_priv}/meta"]

    def test_health_and_security_headers(self):
        st, hd, body = self.anon.req("GET", "/health")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body), {"ok": 1, "outbound_guard": 1})
        self.assertIn("default-src 'self'", hd["Content-Security-Policy"])
        self.assertEqual(hd["X-Frame-Options"], "DENY")
        self.assertEqual(hd["Referrer-Policy"], "no-referrer")
        self.assertIn("noindex", hd["X-Robots-Tag"])
        self.assertIsNone(hd["Strict-Transport-Security"])  # plain http
        st, hd, _ = self.anon.req("GET", "/health", headers={"X-Forwarded-Proto": "https"})
        self.assertIn("max-age", hd["Strict-Transport-Security"])

    def test_login_cookie_flags(self):
        st, hd = Client(self.srv.base).login("officer1")
        self.assertEqual(st, 200)
        ck = hd["Set-Cookie"].lower()
        for flag in ("httponly", "secure", "samesite=strict", "max-age=43200"):
            self.assertIn(flag, ck)

    def test_api_needs_login_except_public_demo(self):
        for path in self.private_routes() + ["/api/me"]:
            self.assertEqual(self.anon.req("GET", path)[0], 401, path)
        self.assertEqual(self.anon.req("POST", "/api/review", {"finding_id": self.f_priv, "verdict": "ACCEPT"})[0], 401)
        st, _, body = self.anon.req("GET", "/api/projects")
        self.assertEqual([p["id"] for p in json.loads(body)], [self.demo])
        st, _, body = self.anon.req("GET", f"/api/findings?run={self.run_demo}")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)[0]["label"], LABEL)

    def test_member_reads_sorted_findings(self):
        st, _, body = self.c["officer1"].req("GET", f"/api/findings?run={self.run_priv}")
        rows = json.loads(body)
        self.assertEqual([r["severity"] for r in rows], ["Critical", "Major", "Major"])
        self.assertTrue(all(r["label"] == LABEL for r in rows))
        st, _, body = self.c["officer1"].req("GET", f"/api/findings?run={self.run_priv}&severity=Major&family=structures")
        self.assertEqual(len(json.loads(body)), 1)
        st, hd, body = self.c["viewer1"].req("GET", f"/api/evidence/{self.f_priv}.png")
        self.assertEqual((st, hd["Content-Type"]), (200, "image/png"))
        self.assertEqual(self.c["officer1"].req("GET", f"/api/coverage?run={self.run_priv}")[0], 200)

    def test_agreement_matrix(self):
        st, _, body = self.c["viewer1"].req("GET", f"/api/runs/{self.run_priv}/matrix")
        row = json.loads(body)["params"]["design_speed:design_speed"]
        self.assertEqual(sorted(row["documents"]), ["MAIN_REPORT", "SCHEDULE_D"])
        self.assertEqual(row["outcome"]["MAIN_REPORT"]["finding_id"], self.f_mx)
        self.assertIsNone(row["outcome"]["SCHEDULE_D"])     # the reference document
        st, _, body = self.c["viewer1"].req("GET", f"/api/runs/{self.run_priv}/meta")
        self.assertEqual(json.loads(body)["project"], "Synthetic private")

    def test_non_member_gets_404(self):
        for path in self.private_routes():
            self.assertEqual(self.c["outsider"].req("GET", path)[0], 404, path)
        st, _, body = self.c["outsider"].req("GET", "/api/projects")
        self.assertNotIn(self.priv, [p["id"] for p in json.loads(body)])
        self.assertEqual(self.c["outsider"].req("POST", "/api/review", {"finding_id": self.f_priv, "verdict": "ACCEPT"})[0], 404)
        self.assertEqual(self.c["admin1"].req("GET", self.private_routes()[0])[0], 200)

    def test_csrf_required(self):
        cl = self.c["officer1"]
        body = {"finding_id": self.f_priv, "verdict": "NOTE", "reason": "x"}
        self.assertEqual(cl.req("POST", "/api/review", body, csrf=False)[0], 403)
        self.assertEqual(cl.req("POST", "/api/review", body, csrf=False, headers={"X-CSRF-Token": "wrong"})[0], 403)
        self.assertEqual(cl.req("POST", "/api/logout", csrf=False)[0], 403)

    def test_viewer_cannot_review_officer_can(self):
        body = {"finding_id": self.f_priv, "verdict": "ACCEPT"}
        st, _, out = self.c["viewer1"].req("POST", "/api/review", body)  # T-29: viewers review in a sandbox
        self.assertEqual((st, json.loads(out)["sandbox"]), (200, 1))
        self.assertEqual(self.c["officer1"].req("POST", "/api/review", {**body, "verdict": "REJECT"})[0], 422)  # reason required
        st, _, out = self.c["officer1"].req("POST", "/api/review", body)
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(out)["officer"], "officer1")  # identity from the session, not the request
        self.assertEqual(self.c["officer1"].req("POST", "/api/review", {"finding_id": self.f_demo, "verdict": "ACCEPT"})[0], 403)
        self.assertTrue(audit.verify(auth.connect(self.dbp))[0])

    def test_static_ui_and_no_listing(self):
        st, hd, body = self.anon.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("No cloud AI · no outbound calls", body.decode())
        self.assertEqual(self.anon.req("GET", "/static/tokens.css")[0], 200)
        self.assertEqual(self.anon.req("GET", "/static/")[0], 404)
        for p in ("/docs", "/openapi.json"):
            self.assertEqual(self.anon.req("GET", p)[0], 404)
        st, _, body = self.anon.req("GET", f"/api/findings?run=notanumber")
        self.assertNotIn(b"Traceback", body)

    def test_outbound_connect_raises(self):
        self.assertTrue(netguard.installed())
        with self.assertRaises(netguard.OutboundBlocked):
            socket.create_connection(("192.0.2.1", 80), timeout=1)  # TEST-NET-1: blocked before any packet
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        with self.assertRaises(netguard.OutboundBlocked):
            s.sendto(b"x", ("192.0.2.1", 53))
        s.close()
        s = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        with self.assertRaises(netguard.OutboundBlocked):
            s.connect(("2001:db8::1", 443, 0, 0))
        s.close()
        with self.assertRaises(urllib.error.URLError) as cm:  # urllib wraps the OSError
            urllib.request.urlopen("http://192.0.2.1/", timeout=1)
        self.assertIsInstance(cm.exception.reason, netguard.OutboundBlocked)
        self.assertEqual(self.anon.req("GET", "/health")[0], 200)  # loopback still works


class RateLimitTest(unittest.TestCase):
    def test_wrong_password_rate_limited(self):
        with tempfile.TemporaryDirectory() as t:
            dbp = str(Path(t) / "rl.db")
            auth.create_user(auth.connect(dbp), "officer1", PW, "officer")
            srv = Server(webapp.create_app(dbp))
            try:
                cl = Client(srv.base)
                codes = [cl.login("officer1", "wrong password!")[0] for _ in range(5)]
                self.assertEqual(codes, [401] * 5)
                self.assertEqual(cl.login("officer1")[0], 429)  # even the right password is refused now
            finally:
                srv.stop()


class AuthUnitTest(unittest.TestCase):
    def test_password_hash(self):
        h = auth.hash_password(PW)
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(auth.verify_password(PW, h))
        self.assertFalse(auth.verify_password(PW + "x", h))
        self.assertFalse(auth.verify_password(PW, "garbage"))

    def test_cli_user_add(self):
        from samanvay.__main__ import main
        import contextlib, io
        with tempfile.TemporaryDirectory() as t:
            dbp = str(Path(t) / "u.db")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(main(["user", "add", "judge1", "--role", "viewer", "--db", dbp]), 0)
            pw = buf.getvalue().split("password=")[1].strip()
            self.assertEqual(auth.authenticate(auth.connect(dbp), "judge1", pw)["role"], "viewer")


if __name__ == "__main__":
    unittest.main()
