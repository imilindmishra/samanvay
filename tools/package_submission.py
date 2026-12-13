"""Build the single portal zip (PLAN §9, T-44).

python tools/package_submission.py --out build/submission [--max-mb 25] [--video PATH.mp4] [--domain dpr.example.in]
Prints size_mb=, files=, bad_names=, missing= ; exit 1 if over budget or a name breaks the portal rule.

Layout of SAMANVAY_Submission.zip:
  00_README.pdf             judges' quickstart (docs/judges_quickstart.md) + judge credentials (private/judge_credentials.txt)
  01_Concept_Note.pdf       docs/concept_note.pdf
  02_Technical_Doc.pdf      docs/technical.pdf
  03_Sample_Outputs/        docs/sample_outputs/ (synthetic package)
  04_Source_Code.zip        samanvay/ minus private/, build/, runs/, public_pkgs/, data/, sandbox/, docs/sample_outputs/
  05_Demo_Video_480p.mp4    --video (made by the human, T-42)
  portal_only/              real-sample exports (private/portal_only/sample_outputs/; register, letter, summary, coverage)
"""
import argparse, io, re, shutil, sys, zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import md2pdf  # noqa: E402

NAME_OK = re.compile(r"[A-Za-z0-9_ -]+\.[A-Za-z0-9]+")
SOURCE_EXCLUDE = {"private", "build", "runs", "public_pkgs", "data", "sandbox", "__pycache__", ".git"}
SOURCE_EXCLUDE_PATHS = {"docs/sample_outputs"}
PORTAL_ONLY = ("observation_register", "observation_letter", "committee_summary", "coverage")  # html/evidence: too large


def readme_md(domain):
    md = (ROOT / "docs" / "judges_quickstart.md").read_text(encoding="utf-8")
    if domain:
        md = md.replace("$DOMAIN", domain)
    cred = ROOT / "private" / "judge_credentials.txt"
    if cred.exists():
        pairs = [l.split() for l in cred.read_text().splitlines() if l.strip() and not l.startswith("#")]
        md += ("\n\n**Judge accounts** (sign in to practise accept, modify and reject; decisions go to a practice sandbox): "
               + "; ".join(f"`{u}` / `{pw}`" for u, pw, *_ in pairs) + ".\n")
    else:
        md += "\n\n## Judge accounts\n\nCredentials are added when the package is built on the team's machine.\n"
    return md


def source_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(ROOT.rglob("*")):
            rel = p.relative_to(ROOT)
            if not p.is_file() or set(rel.parts) & SOURCE_EXCLUDE or p.suffix == ".pyc" \
                    or any(rel.as_posix().startswith(x + "/") for x in SOURCE_EXCLUDE_PATHS) \
                    or p.suffix in (".db", ".sqlite") or p.name.endswith((".db-wal", ".db-shm")):
                continue
            z.write(p, "samanvay/" + rel.as_posix())
    return buf.getvalue()


def build(out, max_mb=25, video=None, domain=None):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    stage = out / "stage"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir()
    (stage / "00_README.md").write_text(readme_md(domain), encoding="utf-8")
    md2pdf.convert(stage / "00_README.md", out / "00_README.pdf")  # records its hash in out/MANIFEST.sha256
    entries = {"00_README.pdf": (out / "00_README.pdf").read_bytes(),
               "01_Concept_Note.pdf": (ROOT / "docs" / "concept_note.pdf").read_bytes(),
               "02_Technical_Doc.pdf": (ROOT / "docs" / "technical.pdf").read_bytes(),
               "04_Source_Code.zip": source_zip()}
    for p in sorted((ROOT / "docs" / "sample_outputs").iterdir()):
        if p.is_file() and p.name != "MANIFEST.sha256":
            entries[f"03_Sample_Outputs/{p.name}"] = p.read_bytes()
    missing = []
    if video and Path(video).is_file():
        entries["05_Demo_Video_480p.mp4"] = Path(video).read_bytes()
    else:
        missing.append("05_Demo_Video_480p.mp4")
    real = ROOT / "private" / "portal_only" / "sample_outputs"
    for p in sorted(real.iterdir()) if real.is_dir() else []:
        if p.is_file() and p.name.startswith(PORTAL_ONLY):
            entries[f"portal_only/{p.name}"] = p.read_bytes()
    if not any(k.startswith("portal_only/") for k in entries):
        missing.append("portal_only/")
    shutil.rmtree(stage, ignore_errors=True)

    zpath = out / "SAMANVAY_Submission.zip"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in entries.items():
            z.writestr(name, data, compress_type=zipfile.ZIP_STORED if name.endswith((".mp4", ".zip")) else zipfile.ZIP_DEFLATED)
    bad = [n for n in entries if not NAME_OK.fullmatch(n.rsplit("/", 1)[-1])]
    size_mb = zpath.stat().st_size / 2 ** 20
    return {"size_mb": round(size_mb, 2), "files": len(entries), "bad_names": len(bad), "bad": bad, "missing": missing,
            "ok": size_mb <= max_mb and not bad, "zip": str(zpath)}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="build/submission")
    ap.add_argument("--max-mb", type=float, default=25)
    ap.add_argument("--video")
    ap.add_argument("--domain")
    a = ap.parse_args(argv)
    r = build(a.out, a.max_mb, a.video, a.domain)
    for n in r["bad"]:
        print("BAD NAME:", n)
    print(f"size_mb={r['size_mb']} files={r['files']} bad_names={r['bad_names']} missing={','.join(r['missing']) or '-'} zip={r['zip']}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
