"""Freeze the blind key: freeze_key.py KEY [--out FREEZE]  |  freeze_key.py --check FREEZE (exit 1 if changed)."""
import argparse, hashlib, json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("key", nargs="?"); ap.add_argument("--out"); ap.add_argument("--check")
    a = ap.parse_args(argv)
    if a.check:
        fz = json.loads(Path(a.check).read_text())
        key = Path(a.check).parent / fz["key_file"]
        ok = key.exists() and sha(key) == fz["sha256"]
        print(f"frozen_ok={'true' if ok else 'false'}")
        return 0 if ok else 1
    if not a.key:
        ap.error("KEY or --check required")
    key = Path(a.key)
    out = Path(a.out or key.with_name("key_freeze.json"))
    ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).isoformat(timespec="seconds")
    lines = sum(1 for l in key.read_text().splitlines() if l.strip())
    out.write_text(json.dumps({"key_file": key.name, "sha256": sha(key), "records": lines, "frozen_at": ist}, indent=1))
    print(f"records={lines}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
