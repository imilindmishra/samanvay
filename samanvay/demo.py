"""`python -m samanvay seed-demo`: a read-only public demo project built from a package folder.

Creates project `demo` (visibility public-demo) when missing, runs the package into it, keeps a copy of the input
under runs/<run>/input and pre-renders every finding's evidence. `--if-empty` does nothing when the project
already has a run (container start-up). tools/seed_demo.py calls seed() once per public package (T-54).
"""
import shutil
from pathlib import Path

from samanvay import cli as pipeline, evidence_store
from samanvay.web import auth

DEFAULT_INPUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "synth_v1"


def seed(db_path=None, input_dir=DEFAULT_INPUT, name="Demo corridor (synthetic data)", if_empty=False, project_id="demo"):
    db_path = Path(db_path or auth.DEFAULT_DB)
    c = auth.connect(str(db_path))
    if c.execute("SELECT 1 FROM project WHERE id=?", (project_id,)).fetchone() is None:
        auth.create_project(c, name, visibility="public-demo", id=project_id)
    elif if_empty and c.execute("SELECT 1 FROM run WHERE project_id=?", (project_id,)).fetchone():
        return {"seeded": 0}
    c.close()
    s = pipeline.run(input_dir, db_path=db_path, project_id=project_id, workers=1)
    run_dir = Path(s["out"])
    shutil.copytree(input_dir, run_dir / "input", dirs_exist_ok=True)
    c = auth.connect(str(db_path))
    n = evidence_store.prerender(c, s["run_id"], run_dir / "input", run_dir)
    return {"seeded": 1, "run_id": s["run_id"], "findings": s["findings"], "ttff_s": s["ttff_s"], "total_s": s["total_s"], **{f"evidence_{k}": v for k, v in n.items()}}


def add_args(p):
    p.add_argument("--db")
    p.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    p.add_argument("--if-empty", action="store_true")


def cli(ns):
    print(" ".join(f"{k}={v}" for k, v in seed(ns.db, ns.input, if_empty=ns.if_empty).items()))
    return 0
