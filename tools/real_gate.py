"""Real-data regression gate: run the pipeline on the reference DPR and compare with the frozen blind baseline.

python tools/real_gate.py --sample ../sample --out private/runs/gate [--reuse]

Writes <out>/gate.json and prints key=value lines. Exits 1 if recall, cells or wrong findings regress against
the baseline, a rule crashes, or the no-hardcode gate fails. Correct baseline findings that disappear are listed
(rule|key), not forbidden: each must be explained in the error analysis. Skips (exit 0) when the sample is absent.
Numbers only on stdout; everything sample-derived stays under private/.
"""
import argparse, json, os, sqlite3, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "eval")]
import score as S  # noqa: E402
import adjudicate_kit as K  # noqa: E402

BASE = ROOT / "private" / "final_run"
LABELS = ROOT / "private" / "labels"


def compare(db, findings, key, base_db, base_adj):
    """Gate numbers for a run against the baseline: verdicts carried over by rule+key, lost TPs, recall, cells."""
    verdict = {}
    base_ids = K.identities(base_db)
    for fid, v in K.read_verdicts(base_adj).items():
        if fid in base_ids:
            verdict[base_ids[fid]] = v
    new = K.identities(db)
    have = set(new.values())
    inherited = [verdict[i] for i in new.values() if i in verdict]
    lost = sorted(i for i, v in verdict.items() if v == "TP" and i not in have)
    disc = [k for k in key if k.get("type", "discrepancy") == "discrepancy"]
    pairs, _ = S.match([f for f in findings if f["status"] == "FINDING"], disc)
    wrong = {fid for fid, i in new.items() if verdict.get(i) == "FP"}
    cells = S.cell_accuracy(key, db)
    cap = S.cells_captured(key, db)   # any table cell read, named or not; reported only (no baseline yet)
    return {"findings": len(new), "inherited_tp": inherited.count("TP"), "inherited_fp": inherited.count("FP"),
            "unjudged": len(new) - len(inherited), "lost_tp": lost,
            "recall": [len(set(pairs.values())), len(disc)],
            # key items matched by a finding not judged wrong (a wrong finding can overlap a key item by location)
            "recall_not_fp": [len({k for fid, k in pairs.items() if fid not in wrong}), len(disc)],
            "cells": [cells["overall"]["x"], cells["overall"]["n"]],
            "cells_captured": [cap["overall"]["x"], cap["overall"]["n"]] if cap else None,
            "not_verifiable": sum(f["status"] == "NOT_VERIFIABLE" for f in findings)}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/real_gate.py")
    ap.add_argument("--sample", default=str(ROOT.parent / "sample")); ap.add_argument("--out", required=True)
    ap.add_argument("--reuse", action="store_true", help="score an existing run in --out instead of running")
    ap.add_argument("--adj", default=str(LABELS / "adjudication_reconciled.jsonl"))
    a = ap.parse_args(argv)
    sample, out = Path(a.sample), Path(a.out)
    if not sample.is_dir() or not (LABELS / "key.jsonl").exists():
        print("skipped=1 reason=sample_or_key_absent"); return 0
    out.mkdir(parents=True, exist_ok=True)
    db = out / "run.db"
    timings = {}
    if not (a.reuse and db.exists()):
        db.unlink(missing_ok=True)
        os.environ.setdefault("SAMANVAY_WORKERS", "1")
        from samanvay import cli
        timings = cli.run(sample, db_path=db, out_dir=out, project_id="gate")
    key = S.read_jsonl(LABELS / "key.jsonl")
    g = compare(db, S.read_jsonl(out / "findings.jsonl"), key, BASE / "final.db", Path(a.adj))
    base = compare(BASE / "final.db", S.read_jsonl(BASE / "findings.jsonl"), key, BASE / "final.db", Path(a.adj))
    nh = subprocess.run([sys.executable, str(ROOT / "tools" / "no_hardcode_gate.py"), "--root", str(ROOT / "samanvay"),
                         "--root", str(ROOT / "rules"), "--sample-dir", str(sample)], capture_output=True, text=True)
    g.update(no_hardcode_ok=nh.returncode == 0, rules_crashed=timings.get("rules_crashed", 0),
             ttff_s=timings.get("ttff_s"), total_s=timings.get("total_s"))
    fails = []
    if g["recall_not_fp"][0] < base["recall_not_fp"][0]:
        fails.append("recall")
    if g["cells"][0] < base["cells"][0]:
        fails.append("cells")
    if g["inherited_fp"] > base["inherited_fp"]:
        fails.append("wrong_findings")
    g["baseline"] = {k: base[k] for k in ("findings", "inherited_tp", "inherited_fp", "recall", "recall_not_fp", "cells")}
    if g["rules_crashed"] or not g["no_hardcode_ok"]:
        fails.append("crash_or_hardcode")
    g["fails"] = fails
    (out / "gate.json").write_text(json.dumps(g, indent=1))
    for k, v in g.items():
        print(f"{k}={len(v) if k == 'lost_tp' else v}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
