"""No-hardcode gate (T-36): product code and rules must not know the sample.

Fails (exit 1) if a .py/.toml/.csv/.md/.json/.sql file under any --root contains the sample's project number,
a sample file-name stem, or a hard-coded list of page numbers (e.g. `pages = [38, 40, 41]`), which would mean
the code was tuned to particular sample pages.
python tools/no_hardcode_gate.py --root samanvay --root rules [--sample-dir ../sample]
"""
import argparse, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hygiene_check import MARKER, sample_index  # noqa: E402

EXTS = {".py", ".toml", ".csv", ".md", ".json", ".sql", ".txt"}
PAGE_LIST = re.compile(r"\bpages?\w*\s*(?:=|:|in)\s*[\[({]\s*\d+\s*,\s*\d+\s*,\s*\d+", re.I)


def scan(roots, stems):
    problems = []
    for root in roots:
        for p in sorted(Path(root).rglob("*")):
            if p.suffix.lower() not in EXTS or "__pycache__" in p.parts or not p.is_file():
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            low = text.lower()
            if MARKER in low:
                problems.append(f"project_number {p}")
            if any(len(s) >= 6 and s in low for s in stems):
                problems.append(f"sample_name {p}")
            if PAGE_LIST.search(text):
                problems.append(f"page_list {p}")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append", required=True)
    ap.add_argument("--sample-dir", default=str(Path(__file__).resolve().parent.parent.parent / "sample"))
    a = ap.parse_args(argv)
    stems = sample_index(a.sample_dir)[1] if Path(a.sample_dir).exists() else set()
    problems = scan(a.root, stems)
    for x in problems:
        print(x)
    print(f"files_checked_roots={len(a.root)} problems={len(problems)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
