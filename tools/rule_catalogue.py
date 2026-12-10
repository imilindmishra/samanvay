"""Rule catalogue (docs/rule_catalogue.md) generated from rules/ruleset.toml + rules/clause_register.csv.

python tools/rule_catalogue.py --out docs/rule_catalogue.md
"""
import argparse, sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from samanvay.rules.engine import citation, clause_ok, load_rules, resolve_fn  # noqa: E402


def cell(s):
    return " ".join(str(s or "").split()).replace("|", "/")


def build():
    rules, reg = load_rules()
    by_family = defaultdict(list)
    for r in rules:
        by_family[r["family"]].append(r)
    impl = sum(resolve_fn(r["fn"]) is not None for r in rules)
    used = sorted({c for r in rules for c in r["clause_ids"]})
    out = ["# Rule catalogue", "",
           f"Generated from `rules/ruleset.toml` and `rules/clause_register.csv`: {len(rules)} rules "
           f"({impl} implemented) in {len(by_family)} families, citing {len(used)} clause-register rows "
           f"({sum(clause_ok(reg[c]) for c in used)} VERIFIED and signed off).", "",
           "Every finding is machine-generated and pending officer review. A rule whose code value comes from a "
           "register row that is not VERIFIED can only raise Advisory findings. Code values are never written in "
           "the rules themselves: each comes from a register row with its source page.", ""]
    for fam in sorted(by_family):
        out += [f"## {fam}", "", "| Rule | What is checked | Default severity | Basis |", "|---|---|---|---|"]
        for r in by_family[fam]:
            basis = "; ".join(citation(reg[c]) for c in r["clause_ids"]) or r.get("basis") or "Internal consistency"
            what = f"**{cell(r['title'])}.** {cell(r.get('explain'))}"
            out.append(f"| {r['id']} | {what} | {r['severity']} | {cell(basis)} |")
        out.append("")
    out += ["## Clause register rows cited", "", "| Row | Code | Clause / table | Parameter | Value | Status | Source |",
            "|---|---|---|---|---|---|---|"]
    for c in used:
        x = reg[c]
        out.append(f"| {c} | {cell(x['code'])}-{cell(x['edition'])} | {cell(x['clause_table'])} | {cell(x['parameter'])} | "
                   f"{cell(x['value'])} {cell(x['unit'])} | {cell(x['status'])} | {cell(x['source_page'])} |")
    return "\n".join(out) + "\n", len(rules), impl


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/rule_catalogue.md")
    a = ap.parse_args(argv)
    text, n, impl = build()
    Path(a.out).write_text(text, encoding="utf-8")
    print(f"rules={n} implemented={impl} out={a.out}")


if __name__ == "__main__":
    main()
