"""Metrics JSON (eval/score.py) -> Markdown table; aggregate numbers only (shareable).

report.py --metrics runs/<id>/metrics.json [--label "agent-labelled (independent subagent)"] [--out FILE.md]
"""
import argparse, json, sys
from pathlib import Path


def rate(r):
    if not r["n"]:
        return "n/a (n=0)"
    return f"{r['x']}/{r['n']} = {100 * r['value']:.1f}% (95% CI {100 * r['ci_low']:.1f}–{100 * r['ci_high']:.1f}%)"


def table(m, label=""):
    rows = ["| Family | Precision | Recall | F1 | False-Critical | Abstention |", "|---|---|---|---|---|---|"]
    for fam, b in list(m["families"].items()) + [("**All**", m["overall"])]:
        f1 = f"{100 * b['f1']:.1f}%" if b["f1"] is not None else "n/a"
        rows.append(f"| {fam} | {rate(b['precision'])} | {rate(b['recall'])} | {f1} | {b['false_critical']} | "
                    f"{rate(b['abstention'])} |")
    note = f"Precision from {m['precision_source']}; recall on blind key items; matching ±{m['tol_m']:g} m."
    return "\n".join(rows) + "\n\n" + (f"Labels: {label}. " if label else "") + note + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(prog="eval/report.py")
    ap.add_argument("--metrics", required=True); ap.add_argument("--label", default=""); ap.add_argument("--out")
    a = ap.parse_args(argv)
    md = table(json.loads(Path(a.metrics).read_text(encoding="utf-8")), a.label)
    Path(a.out).write_text(md, encoding="utf-8") if a.out else print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
