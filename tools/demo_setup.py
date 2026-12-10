"""Demo data for the video and live demo (T-42).

  python tools/demo_setup.py [--input DIR] [--out DIR]   # run the package + all exports + HTML report
  python tools/demo_setup.py --check [--out DIR]          # ready=1 when the run, exports and HTML exist

Default input is the synthetic package (tests/fixtures/synth_v1); for the public cut pass a public package folder
(e.g. public_pkgs/NH52). Real-sample demo data is built the same way with --out under private/ (never in git).
"""
import argparse, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def build(inp, out):
    from samanvay import cli, db, exports
    s = cli.run(inp, db_path=out / "demo.db", workers=1, project_id="demo")
    c = db.connect(str(out / "demo.db"))
    paths = exports.export_all(c, s["run_id"], out / "exports", run_dir=Path(s["out"]), input_root=inp)
    (out / "demo.json").write_text(json.dumps({"run_id": s["run_id"], "input": str(inp), "ttff_s": s["ttff_s"],
                                               "total_s": s["total_s"], "findings": s["findings"],
                                               "exports": {k: Path(v).name for k, v in paths.items()}}, indent=1))
    return s


def check(out):
    meta = out / "demo.json"
    if not meta.exists():
        return {"ready": 0, "missing": "demo.json"}
    m = json.loads(meta.read_text())
    have = {p.name for p in (out / "exports").glob("*")}
    names = set(m["exports"].values())
    missing = [n for n in names if n not in have] or ([] if len(names) >= 6 else ["exports<6"])
    ok = (out / "demo.db").exists() and not missing
    return {"ready": int(ok), "findings": m["findings"], "exports": len(names), "missing": ",".join(missing) or "-"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, default=ROOT / "tests" / "fixtures" / "synth_v1")
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "demo")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    if not a.check:
        a.out.mkdir(parents=True, exist_ok=True)
        build(a.input, a.out)
    r = check(a.out)
    print(" ".join(f"{k}={v}" for k, v in r.items()))
    return 0 if r["ready"] else 1


if __name__ == "__main__":
    sys.exit(main())
