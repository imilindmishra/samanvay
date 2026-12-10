"""Smoke test of a running SAMANVAY site (T-38). Stdlib only.

  python tools/smoke.py --base https://example.org [--insecure] [--demo] [--expect 'ok==1']

Checks /health, signs in when SMOKE_USER and SMOKE_PASSWORD are set in the environment (otherwise uses the public
demo project), opens a project's latest run, fetches one finding and one evidence image. Prints key=value numbers
and ok=1 when every step passed. --insecure accepts a self-signed certificate (Caddy's local CA on localhost).
--demo (T-54): anonymous, never signs in; every listed project must be public-demo and open with a finding and an
evidence image (the judges' no-login path).
"""
import argparse, json, os, re, ssl, sys, time
import urllib.error, urllib.request

EXPECT = re.compile(r"^(\w+)\s*(==|>=|<=|>|<)\s*(\S+)$")
OPS = {"==": lambda a, b: a == b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
       ">": lambda a, b: a > b, "<": lambda a, b: a < b}


class Site:
    def __init__(self, base, insecure):
        self.base, self.cookie, self.csrf = base.rstrip("/"), None, None
        self.ctx = ssl._create_unverified_context() if insecure else None

    def get(self, path, raw=False, body=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"} if body is not None else {})
        if self.cookie:
            req.add_header("Cookie", self.cookie)   # sent by hand: the session cookie is Secure-only
        if self.csrf and body is not None:
            req.add_header("X-CSRF-Token", self.csrf)
        with urllib.request.urlopen(req, timeout=30, context=self.ctx) as r:
            data = r.read()
            if r.headers.get("Set-Cookie"):
                self.cookie = r.headers["Set-Cookie"].split(";", 1)[0]
            return (data, r.headers) if raw else json.loads(data)


def evidence_png(s, rows):
    for f in rows[:10]:
        detail = s.get(f"/api/finding/{f['id']}")
        for it in detail.get("evidence") or detail.get("items") or []:
            if it.get("kind") in ("crop", "cell"):
                data, h = s.get(f"/api/evidence/{f['id']}/{it['n']}.png", raw=True)
                return int(data[:8] == b"\x89PNG\r\n\x1a\n")
    return 0


def smoke(base, insecure=False, demo=False):
    s, out, t0 = Site(base, insecure), {"ok": 0}, time.time()
    try:
        out["health"] = int(s.get("/health").get("ok") == 1)
        user, pw = os.environ.get("SMOKE_USER"), os.environ.get("SMOKE_PASSWORD")
        if user and pw and not demo:
            s.csrf = s.get("/api/login", body={"username": user, "password": pw})["csrf"]
            out["login"] = 1
        listed = s.get("/api/projects")
        projects = [p for p in listed if p.get("latest_run")]
        out["projects"] = len(projects)
        if not projects:
            return {**out, "error": "no_project_with_run"}
        if demo:
            out["non_demo"] = sum(p.get("visibility") != "public-demo" for p in listed)
        out["findings"] = img = 0
        for p in projects if demo else projects[:1]:
            rows = [f for f in s.get(f"/api/findings?run={p['latest_run']}") if f.get("status") == "FINDING"]
            out["findings"] += len(rows)
            img += evidence_png(s, rows)
        if not out["findings"]:
            return {**out, "error": "no_findings"}
        out["evidence_png"] = img
        out["ok"] = int(out["health"] == 1 and img == (len(projects) if demo else 1) and not out.get("non_demo"))
    except (urllib.error.URLError, OSError, ValueError, KeyError) as e:
        out["error"] = type(e).__name__ + (f"_{e.code}" if hasattr(e, "code") else "")
    out["seconds"] = round(time.time() - t0, 2)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--insecure", action="store_true")
    ap.add_argument("--demo", action="store_true", help="anonymous check of the public demo projects only")
    ap.add_argument("--expect", action="append", default=[])
    ap.add_argument("--retries", type=int, default=10, help="wait for the site to come up (2 s apart)")
    a = ap.parse_args(argv)
    for i in range(a.retries + 1):
        r = smoke(a.base, a.insecure, a.demo)
        if r["ok"] or "health" in r or i == a.retries:
            break
        time.sleep(2)
    print(" ".join(f"{k}={v}" for k, v in r.items()))
    bad = []
    for e in a.expect:
        m = EXPECT.match(e)
        k, op, v = m.groups()
        got = r.get(k)
        try:
            ok = got is not None and OPS[op](float(got), float(v))
        except (TypeError, ValueError):
            ok = OPS[op](str(got), v) if op == "==" else False
        if not ok:
            bad.append(f"{e} (got {got})")
    for b in bad:
        print("FAIL", b)
    return 1 if bad or (not a.expect and not r["ok"]) else 0


if __name__ == "__main__":
    sys.exit(main())
