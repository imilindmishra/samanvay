"""Job worker (T-50): `python -m samanvay worker [--db PATH] [--once]`.

Claims queued jobs one at a time and runs cli.run() for each in a child process (its own session/process group)
with RLIMIT_AS (SAMANVAY_JOB_MEM_MB, default 3072, on top of the inherited address space) and a wall-clock cap (SAMANVAY_JOB_TIMEOUT_S, default 1200).
The child reports per-document progress into the job row; a crash, kill or timeout marks the job failed with an
error_code and never touches the web process. Done jobs move their input to runs/<run_id>/input (evidence).
"""
import os, signal, time, traceback
from multiprocessing import get_context
from pathlib import Path

from samanvay import jobs

MEM_MB = int(os.environ.get("SAMANVAY_JOB_MEM_MB", "3072"))
TIMEOUT_S = float(os.environ.get("SAMANVAY_JOB_TIMEOUT_S", "1200"))
WORKERS = int(os.environ.get("SAMANVAY_WORKERS", "1"))  # extractor processes inside one job
POLL_S = 2.0


def _child(db_path, job_id, mem_mb):
    """Runs in the forked child: limits, then the pipeline, reporting progress into the job row."""
    import resource
    from samanvay import cli
    from samanvay.web import auth
    os.setsid()  # own process group, so a timeout kills the extractor processes too
    # The budget is on top of the address space the fork inherits (a lean `samanvay worker` inherits a few hundred
    # MB; a forked test runner several GB, and SQLite's WAL mmap then fails under a flat cap).
    base = int(Path("/proc/self/statm").read_text().split()[0]) * resource.getpagesize()
    lim = base + mem_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (lim, lim))
    c = auth.connect(db_path)
    j = jobs.get(c, job_id)
    docs = {d["rel_path"]: d for d in jobs.as_dict(j)["documents"]}
    state = {"run": None}
    t0 = time.time()

    def progress(event, *args):
        if state["run"] is None:  # cli.run created the run row before its first event
            # ponytail: newest run of the project; two workers on one project at once could swap ids
            state["run"] = c.execute("SELECT MAX(id) FROM run WHERE project_id=?", (j["project_id"],)).fetchone()[0]
        kw = {"run_id": state["run"]}
        if event == "extracted":
            d = docs.setdefault(args[0], {"rel_path": args[0]})
            d.update(role=args[1], done=1)
            if len(args) > 2:   # the document could not be read: its plain reason
                d["note"] = args[2]
            n = sum(x.get("done", 0) for x in docs.values())
            kw.update(stage=f"extracted {n}/{len(docs)}", progress=round(0.9 * n / max(len(docs), 1), 3),
                      docs=list(docs.values()))
        elif event == "first findings":
            kw.update(ttff_s=round(time.time() - t0, 2))
        jobs.update(c, job_id, **kw)

    try:
        jobs.update(c, job_id, stage="extracting")
        s = cli.run(j["input_dir"], db_path=db_path, workers=WORKERS, progress=progress, project_id=j["project_id"])
        rd = Path(s["out"])
        os.replace(j["input_dir"], rd / "input")
        jobs.update(c, job_id, status="done", stage=jobs.done_stage(docs.values()), progress=1.0, run_id=s["run_id"],
                    ttff_s=s["ttff_s"],
                    total_s=s["total_s"], finished=jobs.now(), input_dir=str(rd / "input"))
        os._exit(0)
    except cli.BadInput as e:   # nothing to check: a plain message, no run behind it
        jobs.update(c, job_id, status="failed", stage="failed", error_code=e.code, run_id=None, finished=jobs.now(),
                    docs=list(docs.values()))
        os._exit(1)
    except BaseException as e:
        traceback.print_exc()   # server log only; the user sees jobs.as_dict()["error"]
        jobs.update(c, job_id, status="failed", stage="failed", error_code=type(e).__name__, finished=jobs.now())
        os._exit(1)


def run_job(db_path, job, timeout_s=None, mem_mb=None):
    """Run one claimed job in a child process and wait; returns the final status."""
    from samanvay.web import auth
    p = get_context("fork").Process(target=_child, args=(str(db_path), job["id"], mem_mb or MEM_MB))
    p.start()
    p.join(timeout_s or TIMEOUT_S)
    code = None
    if p.is_alive():
        code = "timeout"
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.join(10)
    c = auth.connect(db_path)
    try:
        j = jobs.get(c, job["id"])
        if j["status"] == "running":  # the child died without reporting
            code = code or (f"killed_signal_{-p.exitcode}" if (p.exitcode or 0) < 0 else f"exit_{p.exitcode}")
            jobs.update(c, job["id"], status="failed", stage="failed", error_code=code, finished=jobs.now())
        try:
            os.killpg(p.pid, signal.SIGKILL)  # stray extractor processes of a crashed child
        except (ProcessLookupError, PermissionError):
            pass
        return jobs.get(c, job["id"])["status"]
    finally:
        c.close()


def process_one(db_path, **kw):
    """Claim and run the oldest queued job; returns (job_id, status) or None when the queue is empty."""
    from samanvay.web import auth
    c = auth.connect(db_path)
    try:
        job = jobs.claim_next(c, os.getpid())
    finally:
        c.close()
    if job is None:
        return None
    return job["id"], run_job(db_path, job, **kw)


def add_args(p):
    p.add_argument("--db", default=None, help="SQLite file (default: the web app's database)")
    p.add_argument("--once", action="store_true", help="run queued jobs, then exit")


def cli(ns):
    from samanvay import netguard
    from samanvay.web import auth
    netguard.install()
    path = ns.db or auth.DEFAULT_DB
    c = auth.connect(path)
    # ponytail: assumes one worker container; with several, check worker_pid liveness instead
    c.execute("UPDATE job SET status='failed', stage='failed', error_code='worker_restarted', finished=? "
              "WHERE status='running'", (jobs.now(),))
    c.commit()
    c.close()
    while True:
        r = process_one(path)
        if r:
            print(f"job={r[0]} status={r[1]}", flush=True)
        elif ns.once:
            return 0
        else:
            time.sleep(POLL_S)
