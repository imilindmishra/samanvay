"""Seed the open, read-only demo projects (T-54): synthetic package + the public tender packages.

  python tools/seed_demo.py [--pkgs DIR] [--synth DIR] [--db DB] [--if-empty] [--expect 'projects>=4' ...]
  python tools/seed_demo.py --prerender-only --project X [--db DB]    # evidence images of X's latest run

Each package folder becomes a project with visibility public-demo (anyone may read, nobody may change), runs through
the same pipeline as an upload (samanvay.demo.seed: run, copy input, pre-render every finding's evidence). Public
package folders that are missing are skipped, so the synthetic demo works without them. Prints projects=, findings=,
prerendered_pct= (share of FINDING / NOT_VERIFIABLE rows of the seeded projects' latest runs with an evidence
manifest on disk) plus per-project ttff_s / total_s.
"""
import argparse, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from samanvay import demo, evidence_store  # noqa: E402
from samanvay.agg import evaluate  # noqa: E402
from samanvay.web import auth  # noqa: E402

# (project id, folder under --pkgs or None for --synth, project name); NH515 includes the D-4 GAD volume
PROJECTS = [
    ("demo", None, "Demo corridor (synthetic data)"),
    ("nh52", "NH52", "NH-52 schedules (public tender documents)"),
    ("nh515", "NH515", "NH-515 Pkg-3 DPR with GADs (public tender documents)"),
    ("nh744a", "NH744A", "NH-744A technical schedules (public tender documents)"),
]


def latest_run(c, project_id):
    r = c.execute("SELECT MAX(id) FROM run WHERE project_id=?", (project_id,)).fetchone()
    return r[0] if r else None


def prerender_project(db_path, project_id):
    c = auth.connect(str(db_path))
    run = latest_run(c, project_id)
    if run is None:
        raise SystemExit(f"project {project_id} has no run")
    rd = evidence_store.run_dir_for(db_path, run)
    return evidence_store.prerender(c, run, rd / "input", rd)


def stats(db_path, ids):
    c = auth.connect(str(db_path))
    out = {"projects": 0, "findings": 0}
    rendered = total = 0
    for pid in ids:
        run = latest_run(c, pid)
        if run is None:
            continue
        out["projects"] += 1
        out["findings"] += c.execute("SELECT COUNT(*) FROM finding WHERE run_id=? AND status='FINDING'", (run,)).fetchone()[0]
        rd = evidence_store.run_dir_for(db_path, run)
        fids = [r[0] for r in c.execute("SELECT id FROM finding WHERE run_id=? AND status!='PASS'", (run,))]
        total += len(fids)
        rendered += sum(evidence_store.manifest_path(rd, f).is_file() for f in fids)
    out["prerendered_pct"] = round(100.0 * rendered / total, 1) if total else 0.0
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkgs", type=Path, default=ROOT / "public_pkgs")
    ap.add_argument("--synth", type=Path, default=demo.DEFAULT_INPUT)
    ap.add_argument("--db", type=Path, default=Path(auth.DEFAULT_DB))
    ap.add_argument("--if-empty", action="store_true", help="skip projects that already have a run")
    ap.add_argument("--prerender-only", action="store_true")
    ap.add_argument("--project", help="with --prerender-only: project id (e.g. the login-only sample project)")
    ap.add_argument("--expect", action="append", default=[])
    a = ap.parse_args(argv)
    os.environ.setdefault("SAMANVAY_WORKERS", "1")

    if a.prerender_only:
        if not a.project:
            ap.error("--prerender-only needs --project")
        n = prerender_project(a.db, a.project)
        r = {**n, **stats(a.db, [a.project])}
    else:
        seeded = []
        for pid, folder, name in PROJECTS:
            inp = a.synth if folder is None else a.pkgs / folder
            if not inp.is_dir():
                print(f"skip {pid}: no folder {inp}")
                continue
            s = demo.seed(a.db, inp, name, if_empty=a.if_empty, project_id=pid)
            if s["seeded"]:
                print(f"{pid} run={s['run_id']} findings={s['findings']} ttff_s={s['ttff_s']} total_s={s['total_s']}", flush=True)
            seeded.append(pid)
        r = stats(a.db, seeded)
    print(" ".join(f"{k}={v}" for k, v in r.items()))
    failed = evaluate(r, a.expect)
    for f in failed:
        print(f"EXPECT FAILED: {f}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
