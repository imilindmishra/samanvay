"""Blind labelling kit (T-34). No SAMANVAY extraction is used: only file names, page/sheet counts and seeds.

label_kit.py --sample DIR --seed 2026 --out private/labels   → worksheets for strata S1–S5 (prints counts)
label_kit.py --validate private/labels/key.jsonl [--expect 'strata==5']  → schema check + counts per stratum

Key records (one JSON object per line):
  discrepancy: {"key_id","stratum":"S1".."S4","type":"discrepancy","family","attribute","locations":[{doc_role,page|sheet,
                chainage_m?,struct?}],"values":[...],"expected_severity","confidence":"sure|likely","source":"blind",
                "labeller","notes","created_at"}
  coverage:    {"key_id","stratum","type":"coverage","unit": "<what was checked, e.g. window W03 or structure 17>",
                "checked": true, "discrepancies": n}
  cell (S5):   {"key_id","stratum":"S5","type":"cell","doc_role","page"|"sheet","row_label","column","value", "cell"?}
"""
import argparse, json, random, re, shutil, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from samanvay.agg import evaluate, fmt  # noqa: E402  (printing helpers only)

STRATA = ["S1", "S2", "S3", "S4", "S5"]
ROLES = {"SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D", "TCS_SCHEDULE", "TCS_DRAWINGS", "PLAN_PROFILE",
         "ROAD_FURNITURE", "GAD", "MAIN_REPORT", "PAVEMENT_REPORT", "TRAFFIC_REPORT", "COST_ESTIMATE",
         "CURVE_REPORT", "PATSC_PPT", "ALIGNMENT_KMZ"}
S3_PARAMS = ["design_speed_kmph", "lanes", "project_start_chainage", "project_end_chainage", "project_length_km",
             "row_width_m", "carriageway_width_m", "paved_shoulder_width_m", "median_width_m",
             "pavement_crust_mm", "design_traffic_msa", "project_cost_cr"]
S5_ALLOC = {"SCHEDULE_A": 50, "SCHEDULE_B": 80, "SCHEDULE_C": 30, "SCHEDULE_D": 30, "TCS_SCHEDULE": 40, "COST_ESTIMATE": 70}


def taxonomy():
    rows = {}
    for line in (HERE / "taxonomy.md").read_text().splitlines():
        m = re.match(r"^\| ([A-Z-]+) \| ([a-z_]+) \|", line)
        if m:
            rows.setdefault(m.group(1), set()).add(m.group(2))
    return rows


def bill_sheets(xlsx):
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True)
    names = list(wb.sheetnames)
    wb.close()
    return names


def make_kit(sample, seed, out):
    rng = random.Random(seed)
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    files = [p for p in sorted(Path(sample).rglob("*")) if p.is_file()]
    windows = sorted(round(rng.random(), 4) for _ in range(10))
    (out / "S2_windows.json").write_text(json.dumps({
        "seed": seed, "how": "window k covers [start + f*(L-1000), +1000 m) where start/L are the project limits "
                             "you read from the documents; f below", "fractions": windows}, indent=1))
    xlsx = [p for p in files if p.suffix.lower() in (".xlsx", ".xlsm")]
    sheets = {}
    for p in xlsx:
        try:
            sheets[p.name] = bill_sheets(p)
        except Exception:
            sheets[p.name] = []
    s4 = {name: rng.sample(range(len(sh)), k=min(3, len(sh))) for name, sh in sheets.items() if sh}
    (out / "S4_bill_sheets.json").write_text(json.dumps({
        "seed": seed, "how": "for the cost-estimate workbook, re-add the sheets at these 0-based indexes among its "
                             "BILL/measurement sheets (skip to the next bill sheet if an index is not a bill sheet)",
        "indexes": s4}, indent=1))
    (out / "S5_cells.json").write_text(json.dumps({"seed": seed, "allocation": S5_ALLOC, "total": sum(S5_ALLOC.values()),
        "how": "pick cells with random.Random(seed) over each document's table body rows and columns; transcribe "
               "exactly as printed"}, indent=1))
    (out / "S3_params.json").write_text(json.dumps({"params": S3_PARAMS}, indent=1))
    (out / "S1_structures.md").write_text("S1: enumerate EVERY structure listed in Schedule B (bridges, culverts, "
                                          "VUP/LVUP/SVUP/PUP, ROB/RUB, flyovers). For each, compare with the cost "
                                          "estimate, plan & profile callouts, TCS schedule and any GAD. One coverage "
                                          "record per structure; one discrepancy record per mismatch.\n")
    shutil.copy(HERE / "taxonomy.md", out / "TAXONOMY.md")
    if (HERE / "labeller_brief.md").exists():
        shutil.copy(HERE / "labeller_brief.md", out / "BRIEF.md")
    return {"files": len(files), "windows": len(windows), "s3_params": len(S3_PARAMS),
            "s4_sheets": sum(len(v) for v in s4.values()), "s5_cells": sum(S5_ALLOC.values())}


def validate(path):
    tax = taxonomy()
    counts = {s: 0 for s in STRATA}
    res = {"records": 0, "errors": 0, "discrepancies": 0, "coverage": 0, "cells": 0}
    seen = set()
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        res["records"] += 1
        try:
            o = json.loads(line)
            assert o["key_id"] not in seen; seen.add(o["key_id"])
            assert o["stratum"] in STRATA
            t = o["type"]
            if t == "discrepancy":
                assert o["stratum"] != "S5"
                assert o["attribute"] in tax.get(o["family"], set()), (o["family"], o["attribute"])
                assert o["locations"] and all(l.get("doc_role") in ROLES for l in o["locations"])
                assert o.get("source", "blind") in ("blind", "adjudicated")
                res["discrepancies"] += 1
            elif t == "coverage":
                assert o["stratum"] != "S5" and o.get("checked") is True
                res["coverage"] += 1
            elif t == "cell":
                assert o["stratum"] == "S5" and o["doc_role"] in ROLES and ("page" in o or "sheet" in o)
                assert "value" in o and "row_label" in o and "column" in o
                res["cells"] += 1
            else:
                raise AssertionError(t)
            counts[o["stratum"]] += 1
        except Exception as e:
            res["errors"] += 1
            print(f"line {i + 1}: invalid ({type(e).__name__}: {e})", file=sys.stderr)
    res.update({f"n_{k.lower()}": v for k, v in counts.items()})
    res["strata"] = sum(1 for v in counts.values() if v)
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample"); ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--out", default=str(HERE.parent / "private" / "labels"))
    ap.add_argument("--validate"); ap.add_argument("--expect", action="append", default=[])
    a = ap.parse_args(argv)
    if a.validate:
        res = validate(a.validate)
    elif a.sample:
        res = make_kit(a.sample, a.seed, a.out)
    else:
        ap.error("--sample or --validate required")
    for k, v in res.items():
        print(f"{k}={fmt(v)}")
    failed = evaluate(res, a.expect)
    if a.validate and res["errors"]:
        failed.append(f"errors={res['errors']}")
    for f in failed:
        print("EXPECT FAILED:", f, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
