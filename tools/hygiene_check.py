"""Data-hygiene gate: keeps sample data out of every package.

hygiene_check.py --root DIR [--zip FILE] --sample-dir DIR [--skip PREFIX ...]
Fails (exit 1) if a file:
  - has the sha256 of a sample file;
  - is a text file containing the sample's project number (MARKER) or a sample file-name stem;
  - is a .pdf/.xlsx/.xls/.pptx/.kmz/.kml/.docx not listed in any MANIFEST.sha256 under the root;
  - sits under private/ or runs/ (zip mode; the root scan skips those folders and public_pkgs/, data/);
  - is larger than 20 MB.
"""
import argparse, hashlib, json, os, re, sys, zipfile
from pathlib import Path

BINARY_EXT = {".pdf", ".xlsx", ".xls", ".pptx", ".kmz", ".kml", ".docx"}
TEXT_EXT = {".py", ".md", ".txt", ".csv", ".json", ".toml", ".html", ".js", ".css", ".sql", ".yaml", ".yml",
            ".cfg", ".ini", ".sh", ".xml", ".svg", ".jsonl", "", ".caddyfile"}
SKIP_DIRS = {"private", "runs", "public_pkgs", "data", "__pycache__", ".git", ".venv", "node_modules"}
FORBIDDEN_DIRS = {"private", "runs"}
MAX_BYTES = 20 * 1024 * 1024
IMAGE_PAYLOAD = re.compile(r"data:image/[\w.+-]+;base64,[a-z0-9+/=]+")   # matched on lower-cased text
MARKER = "75" + "3"  # sample project number, split so this file passes its own gate
CACHE = Path(__file__).resolve().parent.parent / "private" / ".sample_hashes.json"


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sample_index(sample_dir):
    """sha256 set + file-name stems of the sample (cached by path/size/mtime)."""
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text())
        except Exception:
            cache = {}
    hashes, stems, new = set(), set(), {}
    for p in sorted(Path(sample_dir).rglob("*")):
        if not p.is_file():
            continue
        st = p.stat()
        key = f"{p}|{st.st_size}|{int(st.st_mtime)}"
        h = cache.get(key) or sha256_file(p)
        new[key] = h
        hashes.add(h)
        stems.add(p.stem.lower())
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(new))
    except OSError:
        pass
    return hashes, stems


def manifest_hashes(root):
    allowed = set()
    for m in Path(root).rglob("MANIFEST.sha256"):
        if any(part in SKIP_DIRS for part in m.relative_to(root).parts):
            continue
        for line in m.read_text().splitlines():
            parts = line.split()
            if parts and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
                allowed.add(parts[0])
    return allowed


def check_blob(rel, data, sample_hashes, stems, allowed, problems):
    ext = Path(rel).suffix.lower()
    h = sha256_bytes(data)
    if len(data) > MAX_BYTES:
        problems.append(f"too_large {rel}")
    if h in sample_hashes:
        problems.append(f"sample_hash {rel}")
    if ext in BINARY_EXT and h not in allowed:
        problems.append(f"binary_not_in_manifest {rel}")
    if ext in TEXT_EXT or Path(rel).name.lower() in ("caddyfile", "dockerfile", "license", "notice"):
        try:
            text = data.decode("utf-8", errors="ignore").lower()
        except Exception:
            text = ""
        text = IMAGE_PAYLOAD.sub("", text)   # embedded images (HTML report): random base64, not text
        if MARKER in text:
            problems.append(f"contains_marker {rel}")
        for s in stems:
            if len(s) >= 6 and s in text:
                problems.append(f"contains_sample_name {rel}")
                break


def scan_root(root, sample_hashes, stems, skips):
    root = Path(root).resolve()
    allowed = manifest_hashes(root)
    problems = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = Path(dirpath).relative_to(root)
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            rel = (rel_dir / fn).as_posix()
            if any(rel.startswith(s) for s in skips) or fn.endswith(".pyc"):
                continue
            check_blob(rel, (Path(dirpath) / fn).read_bytes(), sample_hashes, stems, allowed, problems)
    return problems


def scan_zip(zpath, sample_hashes, stems, skips, allowed):
    problems = []
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            rel = info.filename
            if any(rel.startswith(s) for s in skips):
                continue
            if set(Path(rel).parts) & FORBIDDEN_DIRS:
                problems.append(f"forbidden_dir {rel}")
            data = z.read(info)
            if rel.lower().endswith(".zip"):
                import io, tempfile
                with tempfile.NamedTemporaryFile(suffix=".zip") as t:
                    t.write(data); t.flush()
                    problems += [f"{rel}!{p}" for p in scan_zip(t.name, sample_hashes, stems, [], allowed)]
                continue
            check_blob(rel, data, sample_hashes, stems, allowed, problems)
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="where MANIFEST.sha256 files are looked up (default: current folder)")
    ap.add_argument("--zip")
    ap.add_argument("--sample-dir", required=True)
    ap.add_argument("--skip", action="append", default=[], help="path prefix to skip (repeatable)")
    a = ap.parse_args(argv)
    hashes, stems = sample_index(a.sample_dir)
    if a.zip:
        problems = scan_zip(a.zip, hashes, stems, a.skip, manifest_hashes(a.root))
    else:
        problems = scan_root(a.root, hashes, stems, a.skip)
    for p in problems:
        print("HYGIENE FAIL:", p)
    print(f"problems={len(problems)}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
