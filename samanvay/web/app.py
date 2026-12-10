"""SAMANVAY web app (T-28): JSON API + static UI. Run: python -m samanvay serve --port 8765

Auth model: server-side sessions (cookie `samanvay_session`), CSRF header `X-CSRF-Token` on every unsafe /api
request except /api/login, roles admin/officer/viewer, per-project membership (non-member → 404; anonymous → 401,
except projects with visibility 'public-demo', which anyone may read but nobody may change).
Route handlers get the DB and user with `Depends(ctx)`; use `project_for_read(...)` / `run_for_read(...)`
for access checks.

Review (T-29): POST /api/review {finding_id, verdict ACCEPT|REJECT|MODIFY|NOTE|REOPEN, reason, new_severity, new_text} and
POST /api/review/bulk {finding_ids, verdict ACCEPT|NOTE}; the officer is the logged-in account. REOPEN undoes the
decision: the finding reads as pending again everywhere, the row stays in the history. Officers/admins
write the hash-chained `review` table (member, non-demo projects); viewers (judges) write `sandbox_review`, so the
real audit log stays clean. GET /api/finding/<id> is the review card (why, clause cards, evidence, history).
Evidence images follow samanvay/evidence_store.py; exports: GET /api/runs/<run>/export/<fmt>?final=1 (exports.py).
"""
import json, os, secrets, tempfile, threading, time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from samanvay import LABEL, audit, evidence_store, exports, jobs, netguard
from samanvay.docnames import NAMES
from samanvay.web import auth, upload

STATIC = Path(__file__).with_name("static")
COOKIE = "samanvay_session"
CSRF_HEADER = "x-csrf-token"
SEV_ORDER = "CASE f.severity WHEN 'Critical' THEN 0 WHEN 'Major' THEN 1 WHEN 'Minor' THEN 2 WHEN 'Advisory' THEN 3 ELSE 4 END"
LOGIN_LIMIT, LOGIN_WINDOW_S = 5, 60
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


class Login(BaseModel):
    username: str
    password: str


class Review(BaseModel):
    finding_id: int
    verdict: str
    reason: str | None = None
    new_severity: str | None = None
    new_text: str | None = None


class NewProject(BaseModel):
    name: str


class BulkReview(BaseModel):
    finding_ids: list[int]
    verdict: str = "ACCEPT"
    reason: str | None = None


EXPORT_TYPES = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                "pdf": "application/pdf", "csv": "text/csv", "zip": "application/zip", "html": "text/html"}


async def _safe(call_next, request):
    try:
        return await call_next(request)
    except Exception:  # errors never carry stack traces to the client
        return JSONResponse({"detail": "internal error"}, 500)


def create_app(db_path=None):
    netguard.install()
    db_path = db_path or auth.DEFAULT_DB
    c0 = auth.connect(db_path)  # create tables once
    audit.allow_reopen(c0)
    c0.close()
    data_dir = Path(db_path).resolve().parent
    attempts, lock = defaultdict(deque), threading.Lock()  # ponytail: per-process login limiter; shared store if >1 web worker

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def ctx(request: Request):
        c = auth.connect(db_path)
        try:
            yield c, auth.session_user(c, request.cookies.get(COOKIE))
        finally:
            c.close()

    def need_user(user):
        if user is None:
            raise HTTPException(401, "login required")
        return user

    def project_for_read(c, user, project_id):
        p = c.execute("SELECT * FROM project WHERE id=?", (project_id,)).fetchone()
        if p and p["visibility"] == "public-demo":
            return p
        need_user(user)
        if not p or not auth.is_member(c, p["id"], user):
            raise HTTPException(404, "not found")
        return p

    def run_for_read(c, user, run_id):
        r = c.execute("SELECT * FROM run WHERE id=?", (run_id,)).fetchone()
        if r is None:
            need_user(user)
            raise HTTPException(404, "not found")
        project_for_read(c, user, r["project_id"])
        return r

    def review_source(u):
        """(review table, officer filter): viewers see and write only their own sandbox decisions."""
        return ("sandbox_review", u["name"]) if u is not None and u["role"] == "viewer" else ("review", None)

    def run_dir(run_id):
        return data_dir / "runs" / str(run_id)

    def input_root(rd):
        return rd / "input" if (rd / "input").is_dir() else None

    def evidence_items(c, finding_id, run_id):
        """Manifest items (rendered lazily when the run's input folder exists), else provenance only."""
        rd = run_dir(run_id)
        root = input_root(rd)
        m = evidence_store.ensure_evidence(c, finding_id, root, rd) if root else evidence_store.load(rd, finding_id)
        if m is None:
            return [{**s, "kind": "none", "reason": "evidence images not rendered"} for s in evidence_store.sources(c, finding_id)]
        return m["items"]

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if (request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/") and path != "/api/login"):
            c = auth.connect(db_path)
            try:
                u = auth.session_user(c, request.cookies.get(COOKIE))
            finally:
                c.close()
            sent = request.headers.get(CSRF_HEADER, "")
            if u is None:
                resp = JSONResponse({"detail": "login required"}, 401)
            elif not sent or not secrets.compare_digest(sent, u["csrf"]):
                resp = JSONResponse({"detail": "CSRF token missing or wrong"}, 403)
            else:
                resp = await _safe(call_next, request)
        else:
            resp = await _safe(call_next, request)
        resp.headers.update(SECURITY_HEADERS)
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            resp.headers["Strict-Transport-Security"] = "max-age=31536000"
        if path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/health")
    def health():
        return {"ok": 1, "outbound_guard": int(netguard.installed())}

    @app.post("/api/login")
    def login(body: Login, request: Request, cx=Depends(ctx)):
        c, _ = cx
        ip, now = request.client.host if request.client else "?", time.monotonic()
        with lock:
            q = attempts[ip]
            while q and now - q[0] > LOGIN_WINDOW_S:
                q.popleft()
            if len(q) >= LOGIN_LIMIT:
                raise HTTPException(429, "Too many attempts, wait a minute")
            q.append(now)  # counted before checking, so parallel guesses cannot all pass the limit
        u = auth.authenticate(c, body.username, body.password)
        if u is None:
            raise HTTPException(401, "wrong username or password")  # only failures count: 5 per minute per IP
        with lock:
            if now in q:
                q.remove(now)
        raw, csrf = auth.new_session(c, u["id"])
        resp = JSONResponse({"user": u["name"], "role": u["role"], "csrf": csrf})
        resp.set_cookie(COOKIE, raw, max_age=auth.SESSION_HOURS * 3600, httponly=True, secure=True,
                        samesite="strict", path="/")
        return resp

    @app.post("/api/logout")
    def logout(request: Request, cx=Depends(ctx)):
        auth.end_session(cx[0], request.cookies.get(COOKIE))
        resp = JSONResponse({"ok": 1})
        resp.delete_cookie(COOKIE, path="/")
        return resp

    @app.get("/api/me")
    def me(cx=Depends(ctx)):
        u = need_user(cx[1])
        return {"user": u["name"], "role": u["role"], "csrf": u["csrf"]}

    @app.get("/api/projects")
    def projects(cx=Depends(ctx)):
        c, u = cx
        q = ("SELECT p.id, p.name, p.visibility, p.created, (SELECT MAX(id) FROM run WHERE project_id=p.id) AS latest_run"
             " FROM project p WHERE p.visibility='public-demo'")
        args = []
        if u is not None and u["role"] == "admin":
            q = q.replace(" WHERE p.visibility='public-demo'", "")
        elif u is not None:
            q += " OR p.id IN (SELECT project_id FROM membership WHERE user_id=?)"
            args = [u["id"]]
        rows = [dict(r) for r in c.execute(q + " ORDER BY p.name", args)]
        for r in rows:
            j = c.execute("SELECT * FROM job WHERE project_id=? AND status IN ('queued','running') ORDER BY id DESC LIMIT 1",
                          (r["id"],)).fetchone()
            r["active_job"] = j and {k: jobs.as_dict(j)[k] for k in ("id", "status", "docs_done", "docs_total")}
        return rows

    @app.get("/api/runs")
    def runs(project: str, cx=Depends(ctx)):
        c, u = cx
        project_for_read(c, u, project)
        return [dict(r) for r in c.execute(
            "SELECT id, project_id, started, finished, code_version, ruleset_sha FROM run WHERE project_id=? ORDER BY id DESC",
            (project,))]

    @app.get("/api/findings")
    def findings(run: int, severity: str | None = None, status: str | None = None, family: str | None = None,
                 document: int | None = None, cx=Depends(ctx)):
        c, u = cx
        run_for_read(c, u, run)
        t, mine = review_source(u)
        last = f"(SELECT {{}} FROM {t} WHERE finding_id=f.id AND verdict!='NOTE'{' AND officer=?' if mine else ''} ORDER BY id DESC LIMIT 1)"
        cols = ("verdict", "officer", "reason", "new_severity")
        q = ("SELECT f.*, r.family, r.title AS rule_title, "
             + ", ".join(f"{last.format(k)} AS review_{k}" for k in cols)
             + " FROM finding f LEFT JOIN rule r ON r.id=f.rule_id WHERE f.run_id=?")
        args = [mine] * len(cols) if mine else []
        args.append(run)
        if status:
            q += " AND f.status=?"; args.append(status)
        else:
            q += " AND f.status!='PASS'"
        if severity:
            sev = severity.split(",")
            q += f" AND f.severity IN ({','.join('?' * len(sev))})"; args += sev
        if family:
            q += " AND r.family=?"; args.append(family)
        if document is not None:
            q += (" AND EXISTS (SELECT 1 FROM evidence e JOIN fact ft ON ft.id=e.fact_id JOIN extract x ON x.id=ft.extract_id"
                  " WHERE e.finding_id=f.id AND x.doc_id=?)"); args.append(document)
        rows = [dict(r) for r in c.execute(q + f" ORDER BY {SEV_ORDER}, f.confidence DESC, f.id", args)]
        for r in rows:
            if r["review_verdict"] == "REOPEN":  # decision undone: pending again
                r.update({f"review_{k}": None for k in cols})
            r["label"] = r.get("label") or LABEL
            r["obs"] = exports.obs_id(r["id"])
        return rows

    @app.get("/api/coverage")
    def coverage(run: int, cx=Depends(ctx)):
        c, u = cx
        run_for_read(c, u, run)
        docs = c.execute(
            "SELECT d.id, d.rel_path, d.role, d.kind, d.pages, COUNT(p.no) AS pages_read,"
            " SUM(CASE WHEN p.text_chars > 0 THEN 1 ELSE 0 END) AS text_pages,"
            " (SELECT COUNT(*) FROM extract x WHERE x.doc_id=d.id) AS extracts"
            " FROM document d LEFT JOIN page p ON p.doc_id=d.id WHERE d.run_id=? GROUP BY d.id ORDER BY d.id", (run,))
        rules = c.execute("SELECT s.*, r.title, r.family FROM rule_stat s LEFT JOIN rule r ON r.id=s.rule_id"
                          " WHERE s.run_id=? ORDER BY s.rule_id", (run,))
        return {"documents": [{**dict(r), "name": NAMES.get(r["role"])} for r in docs], "rules": [dict(r) for r in rules]}

    @app.get("/api/runs/{run}/meta")
    def run_meta(run: int, cx=Depends(ctx)):
        c, u = cx
        r = run_for_read(c, u, run)
        p = c.execute("SELECT name, visibility FROM project WHERE id=?", (r["project_id"],)).fetchone()
        n = dict(c.execute("SELECT status, COUNT(*) FROM finding WHERE run_id=? GROUP BY status", (run,)).fetchall())
        return {"run": run, "project": p["name"] if p else "", "started": r["started"], "project_id": r["project_id"],
                "visibility": p["visibility"] if p else None, "names": NAMES,
                "counts": {"findings": n.get("FINDING", 0), "not_verifiable": n.get("NOT_VERIFIABLE", 0)}}

    @app.get("/api/runs/{run}/matrix")
    def agreement_matrix(run: int, cx=Depends(ctx)):
        """Parameter x document table of C07/C08/C36 with each cell's outcome (reference / agrees / differs)."""
        from samanvay.rules.consistency import matrix
        c, u = cx
        run_for_read(c, u, run)
        out = {}
        for f in c.execute("SELECT id, status, fingerprint, message FROM finding WHERE run_id=? AND rule_id IN"
                           " ('C07','C08','C36')", (run,)):
            key = f["fingerprint"].split("|")[1].split("#")[0]
            cur = out.get(key)
            if cur is None or (f["status"] == "FINDING" and cur["status"] != "FINDING"):
                out[key] = {"status": f["status"], "finding_id": f["id"], "message": f["message"]}
        m = matrix(c, run)
        for k, row in m.items():
            row["outcome"] = {role: out.get(f"{k}@{role}") for role in row["documents"]}
        return {"params": {k: v for k, v in m.items() if v["documents"]}, "names": NAMES}

    @app.get("/api/runs/{run}/diff/{old}")
    def run_diff(run: int, old: int, cx=Depends(ctx)):
        """Re-check: previous run's findings resolved / still open / not re-checked, plus new ones (T-47)."""
        from samanvay import revision
        c, u = cx
        a, b = run_for_read(c, u, old), run_for_read(c, u, run)
        if a["project_id"] != b["project_id"]:
            raise HTTPException(400, "runs belong to different projects")
        return revision.diff(c, old, run)

    @app.get("/api/evidence/{finding_id}.png")
    def evidence(finding_id: int, cx=Depends(ctx)):
        c, u = cx
        f = c.execute("SELECT run_id FROM finding WHERE id=?", (finding_id,)).fetchone()
        if f is None:
            need_user(u)
            raise HTTPException(404, "not found")
        run_for_read(c, u, f["run_id"])
        png = data_dir / "runs" / str(f["run_id"]) / "evidence" / f"{finding_id}.png"
        if not png.is_file():  # otherwise the first rendered crop of the manifest
            crops = [it for it in evidence_items(c, finding_id, f["run_id"]) if it.get("png")]
            png = evidence_store.png_path(run_dir(f["run_id"]), crops[0]) if crops else None
        if png is None or not png.is_file():
            raise HTTPException(404, "evidence image not rendered")
        return FileResponse(png, media_type="image/png")

    @app.get("/api/evidence/{finding_id}/{n}.png")
    def evidence_item(finding_id: int, n: int, cx=Depends(ctx)):
        c, u = cx
        f = c.execute("SELECT run_id FROM finding WHERE id=?", (finding_id,)).fetchone()
        if f is None:
            need_user(u)
            raise HTTPException(404, "not found")
        run_for_read(c, u, f["run_id"])
        it = next((it for it in evidence_items(c, finding_id, f["run_id"]) if it["n"] == n), None)
        png = evidence_store.png_path(run_dir(f["run_id"]), it)
        if png is None or not png.is_file():
            raise HTTPException(404, "evidence image not rendered")
        return FileResponse(png, media_type="image/png")

    @app.get("/api/finding/{finding_id}")
    def finding_detail(finding_id: int, cx=Depends(ctx)):
        c, u = cx
        f = c.execute("SELECT f.*, r.family, r.title AS rule_title, r.params_json, r.clause_ids FROM finding f"
                      " LEFT JOIN rule r ON r.id=f.rule_id WHERE f.id=?", (finding_id,)).fetchone()
        if f is None:
            need_user(u)
            raise HTTPException(404, "not found")
        run_for_read(c, u, f["run_id"])
        meta = json.loads(f["params_json"] or "{}")
        items = evidence_items(c, finding_id, f["run_id"])
        for it in items:
            it["url"] = f"/api/evidence/{finding_id}/{it['n']}.png" if it.get("png") else None
            it.pop("png", None)
        t, mine = review_source(u)
        hist = c.execute(f"SELECT id, officer, verdict, reason, new_severity, ts, hash FROM {t} WHERE finding_id=?"
                         + (" AND officer=?" if mine else "") + " ORDER BY id", [finding_id] + ([mine] if mine else []))
        fd = {k: f[k] for k in f.keys() if k not in ("params_json", "clause_ids")}
        fd["label"] = fd.get("label") or LABEL
        return {"finding": fd, "obs": exports.obs_id(finding_id), "explain": meta.get("explain", ""),
                "params": meta.get("params", {}), "clauses": exports.clause_cards(json.loads(f["clause_ids"] or "[]")),
                "evidence": items, "reviews": [dict(r) for r in hist], "sandbox": int(t == "sandbox_review")}

    @app.get("/api/runs/{run}/export/{fmt}")
    def export(run: int, fmt: str, final: int = 0, cx=Depends(ctx)):
        c, u = cx
        if fmt not in EXPORT_TYPES:
            raise HTTPException(404, "unknown export format")
        run_for_read(c, u, run)
        t, mine = review_source(u)
        rd = run_dir(run)
        with tempfile.TemporaryDirectory() as tmp:
            path = exports.export_all(c, run, tmp, [fmt], bool(final), rd, input_root(rd), review_table=t,
                                      officer=mine)[fmt]
            data = Path(path).read_bytes()
            name = Path(path).name
        return Response(data, media_type=EXPORT_TYPES[fmt], headers={"Content-Disposition": f'attachment; filename="{name}"'})

    def review_target(c, u, finding_id):
        """Table to write for this user and finding, after access checks."""
        f = c.execute("SELECT run_id FROM finding WHERE id=?", (finding_id,)).fetchone()
        if f is None:
            raise HTTPException(404, "not found")
        p = project_for_read(c, u, run_for_read(c, u, f["run_id"])["project_id"])
        if u["role"] == "viewer":
            return "sandbox_review"
        if p["visibility"] == "public-demo" or not auth.is_member(c, p["id"], u):
            raise HTTPException(403, "project is read-only")
        return "review"

    def check_review(verdict, reason, new_severity, new_text):
        reason, new_text = (reason or "").strip(), (new_text or "").strip()
        if verdict not in ("ACCEPT", "REJECT", "MODIFY", "NOTE", "REOPEN"):
            raise HTTPException(422, "bad verdict")
        if verdict == "REOPEN":
            reason = reason or "Decision undone"
        if len(reason) > 2000 or len(new_text) > 1000:
            raise HTTPException(422, "text too long")
        if verdict in ("REJECT", "MODIFY", "NOTE") and not reason:
            raise HTTPException(422, f"reason required to {verdict.lower()}")
        if verdict != "MODIFY" and (new_severity or new_text):
            raise HTTPException(422, "only MODIFY changes severity or text")
        if verdict == "MODIFY":
            if new_severity is not None and new_severity not in exports.SEVS:
                raise HTTPException(422, "bad severity")
            if not (new_severity or new_text):
                raise HTTPException(422, "MODIFY needs a new severity or text")
        return exports.modify_reason(new_text, reason) if new_text else reason or None

    @app.post("/api/review")
    def review(body: Review, cx=Depends(ctx)):
        c, u = cx
        u = need_user(u)
        table = review_target(c, u, body.finding_id)
        reason = check_review(body.verdict, body.reason, body.new_severity, body.new_text)
        rid = audit.append_review(c, body.finding_id, u["name"], body.verdict, reason, body.new_severity, table=table)
        return {"id": rid, "officer": u["name"], "verdict": body.verdict, "sandbox": int(table == "sandbox_review")}

    @app.post("/api/review/bulk")
    def review_bulk(body: BulkReview, cx=Depends(ctx)):
        c, u = cx
        u = need_user(u)
        if body.verdict not in ("ACCEPT", "NOTE"):
            raise HTTPException(422, "bulk review accepts or notes only")
        ids = list(dict.fromkeys(body.finding_ids))
        if not ids or len(ids) > 500:
            raise HTTPException(422, "1 to 500 findings")
        reason = check_review(body.verdict, body.reason, None, None)
        table = [review_target(c, u, fid) for fid in ids][0]  # every access check before the first write
        rids = [audit.append_review(c, fid, u["name"], body.verdict, reason, table=table) for fid in ids]
        return {"ids": rids, "count": len(rids), "officer": u["name"], "sandbox": int(u["role"] == "viewer")}

    @app.post("/api/projects")
    def new_project(body: NewProject, cx=Depends(ctx)):
        c, u = cx
        u = need_user(u)
        if u["role"] not in ("admin", "officer"):
            raise HTTPException(403, "only officers can create projects")
        name = " ".join(body.name.split())
        if not 1 <= len(name) <= 80:
            raise HTTPException(422, "name must be 1 to 80 characters")
        return {"id": auth.create_project(c, name, owner_id=u["id"]), "name": name}

    @app.get("/api/projects/{project_id}/audit")
    def project_audit(project_id: str, cx=Depends(ctx)):
        """Officer decisions on this project's findings, newest first, and whether the whole hash chain verifies."""
        c, u = cx
        p = project_for_read(c, u, project_id)
        t, mine = review_source(u)
        q = (f"SELECT v.id, v.ts, v.officer, v.finding_id, v.verdict, v.reason, v.new_severity, v.hash FROM {t} v"
             " WHERE v.finding_id IN (SELECT f.id FROM finding f JOIN run r ON r.id=f.run_id WHERE r.project_id=?)"
             + (" AND v.officer=?" if mine else "") + " ORDER BY v.id DESC LIMIT 1000")
        rows = [dict(r) for r in c.execute(q, (p["id"], mine) if mine else (p["id"],))]
        for r in rows:
            r["obs"] = exports.obs_id(r["finding_id"])
        ok, n, _ = audit.verify(c)
        return {"chain_ok": ok, "chain_rows": n, "sandbox": int(bool(mine)), "rows": rows}

    upload.add_routes(app, ctx, project_for_read, data_dir)  # T-50: upload, jobs, data deletion

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


# --- CLI: python -m samanvay serve ---------------------------------------------
def add_args(p):
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--db", default=None, help=f"SQLite file (default {auth.DEFAULT_DB})")


def cli(ns):
    import uvicorn
    netguard.install()
    # Behind Caddy set FORWARDED_ALLOW_IPS to the proxy address so the login limiter sees client IPs.
    uvicorn.run(create_app(ns.db), host=ns.host, port=ns.port, proxy_headers=True,
                forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1"),
                server_header=False, log_level="info")
    return 0
