"""Upload jobs (T-50): the `job` table (web/schema_app.sql), claiming, progress, and deleting a project's data.

The web process only calls create(); `samanvay worker` (worker.py) claims queued jobs and runs the pipeline.
Data layout under the data dir (the folder of the SQLite file):
    uploads/<project_id>/<token>/files/   uploaded documents of one job (input_dir), moved to runs/<run_id>/input/
                                          when the job is done (evidence_store's lazy-render convention)
    runs/<run_id>/                        findings.jsonl, timings.json, evidence/ (crops), input/
CLI: python -m samanvay purge --project ID [--db PATH]   → deleted_runs=N deleted_dirs=M (post-results clean-up, Q-30)
"""
import json, shutil, sqlite3
from datetime import datetime, timezone
from pathlib import Path

STATUSES = ("queued", "running", "done", "failed")
FIELDS = ("id", "project_id", "status", "stage", "progress", "run_id", "ttff_s", "total_s", "created", "started",
          "finished", "error_code")


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create(c, project_id, input_dir, user_id=None, docs=()):
    jid = c.execute("INSERT INTO job (project_id, created_by, input_dir, docs_json, stage, created) VALUES (?,?,?,?,?,?)",
                    (project_id, user_id, str(input_dir), json.dumps([{"rel_path": d, "role": None, "done": 0} for d in docs]),
                     "queued", now())).lastrowid
    c.commit()
    return jid


def claim_next(c, pid=None):
    """Atomically move the oldest queued job to running; returns its row or None."""
    c.execute("BEGIN IMMEDIATE")
    try:
        r = c.execute("UPDATE job SET status='running', stage='starting', started=?, worker_pid=? WHERE id="
                      "(SELECT id FROM job WHERE status='queued' ORDER BY id LIMIT 1) RETURNING *", (now(), pid)).fetchone()
        c.commit()
        return r
    except Exception:
        c.rollback()
        raise


def update(c, job_id, **kw):
    if "docs" in kw:
        kw["docs_json"] = json.dumps(kw.pop("docs"))
    c.execute(f"UPDATE job SET {', '.join(k + '=?' for k in kw)} WHERE id=?", [*kw.values(), job_id])
    c.commit()


def get(c, job_id):
    return c.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()


# user-facing text of a failed job's error_code (never a stack trace: that stays in the worker log)
ERRORS = {"no_documents": "The upload holds no PDF, Excel, PowerPoint or KMZ document",
          "no_readable_documents": "No document in the upload could be read, so nothing was checked",
          "timeout": "The check took longer than the time limit and was stopped",
          "worker_restarted": "The check was interrupted by a server restart; upload the package again",
          "MemoryError": "The check ran out of memory"}


def not_read(docs):
    """'a.pdf (password-protected); b.xlsx (file is damaged)' for documents carrying a reason (worker notes)."""
    return "; ".join(f"{d['rel_path']} ({d['note']})" for d in docs if d.get("note"))


def done_stage(docs):
    nr = not_read(docs)
    return f"done; not read: {nr}"[:500] if nr else "done"


def error_text(code, docs=()):
    if code is None:
        return None
    msg = ERRORS.get(code) or ("The check ran out of memory or was stopped" if code.startswith("killed_signal")
                               else f"The check failed (code {code}); no findings were produced")
    nr = not_read(docs)
    return f"{msg}. Not read: {nr}" if nr else f"{msg}."


def as_dict(r):
    d = {k: r[k] for k in FIELDS}
    d["documents"] = json.loads(r["docs_json"] or "[]")
    d["docs_done"] = sum(x.get("done", 0) for x in d["documents"])
    d["docs_total"] = len(d["documents"])
    d["error"] = error_text(r["error_code"], d["documents"]) if r["status"] == "failed" else None
    return d


def delete_project_data(c, data_dir, project_id):
    """Remove a project's uploads, runs, crops and pipeline rows; keep the project, members and the review log.
    Review rows are append-only and hash-chained, so they stay (pointing at finding ids that no longer exist);
    sandbox reviews go. Raises RuntimeError if a job of the project is running."""
    if c.execute("SELECT 1 FROM job WHERE project_id=? AND status='running'", (project_id,)).fetchone():
        raise RuntimeError("a job of this project is running")
    data_dir = Path(data_dir)
    runs = [r[0] for r in c.execute("SELECT id FROM run WHERE project_id=?", (project_id,))]
    dirs = [data_dir / "uploads" / project_id] + [data_dir / "runs" / str(r) for r in runs]
    q = ",".join("?" * len(runs))
    c.commit()
    c.execute("PRAGMA foreign_keys = OFF")  # review rows keep their finding_id
    try:
        c.execute("BEGIN IMMEDIATE")
        if runs:
            fids = f"SELECT id FROM finding WHERE run_id IN ({q})"
            docs = f"SELECT id FROM document WHERE run_id IN ({q})"
            try:
                c.execute(f"DELETE FROM sandbox_review WHERE finding_id IN ({fids})", runs)
            except sqlite3.OperationalError:
                pass  # store without the web tables
            for sql in (f"DELETE FROM evidence WHERE finding_id IN ({fids})",
                        f"DELETE FROM finding WHERE run_id IN ({q})",
                        f"DELETE FROM rule_stat WHERE run_id IN ({q})",
                        f"DELETE FROM fact WHERE extract_id IN (SELECT id FROM extract WHERE doc_id IN ({docs}))",
                        f"DELETE FROM extract WHERE doc_id IN ({docs})",
                        f"DELETE FROM page WHERE doc_id IN ({docs})",
                        f"DELETE FROM document WHERE run_id IN ({q})",
                        f"DELETE FROM run WHERE id IN ({q})"):
                c.execute(sql, runs)
        c.execute("DELETE FROM job WHERE project_id=?", (project_id,))
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.execute("PRAGMA foreign_keys = ON")
    gone = 0
    for d in dirs:
        if d.is_dir():
            shutil.rmtree(d)
            gone += 1
    c.execute("VACUUM")  # deleted text must not linger in free pages (Q-30 purge); rerun purge if this fails
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # nor in old page copies in the WAL file
    return {"deleted_runs": len(runs), "deleted_dirs": gone}


def add_args(p):
    p.add_argument("--project", required=True)
    p.add_argument("--db", default=None, help="SQLite file (default: the web app's database)")


def cli(ns):
    from samanvay.web import auth
    path = ns.db or auth.DEFAULT_DB
    c = auth.connect(path)
    n = delete_project_data(c, Path(path).resolve().parent, ns.project)
    print(" ".join(f"{k}={v}" for k, v in n.items()))
    return 0
