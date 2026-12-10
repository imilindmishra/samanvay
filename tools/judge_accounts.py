"""Judge accounts for the hosted site (T-54, Q-30). Stdlib only.

  python tools/judge_accounts.py --new private/judge_credentials.txt         # laptop: 3 viewers, random passwords
  python tools/judge_accounts.py --apply - < private/judge_credentials.txt    # server: create/update the viewers
  python tools/judge_accounts.py --reset-sandbox                              # nightly: clear practice decisions

--new writes the file (mode 600) and never prints a password; it refuses to overwrite. The file goes into the portal
zip only, never into source. --apply reads "name password" lines (from stdin with '-', so passwords stay off the
command line), creates each viewer or resets its password, creates the login-only project 'NHAI sample'
(id nhai-sample) if missing and makes every listed viewer a member. Viewers' A/M/R decisions go to sandbox_review,
never to the official review log; --reset-sandbox empties that table (backup service, every 24 h).
"""
import argparse, os, secrets, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from samanvay.web import auth  # noqa: E402

SAMPLE_PROJECT = ("nhai-sample", "NHAI sample")
HEADER = ("# SAMANVAY judge accounts (role: viewer). Site: https://$DOMAIN  (sign in, then open the project 'NHAI sample')\n"
          "# Decisions you record are practice only (sandbox, reset nightly); the official review log is not changed.\n")


def new(path, n=3):
    path = Path(path)
    if path.exists():
        raise SystemExit(f"{path} exists; delete it first to issue new passwords")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(HEADER + "".join(f"judge{i} {secrets.token_urlsafe(15)}\n" for i in range(1, n + 1)))
    return {"accounts": n, "file": str(path)}


def parse(text):
    rows = [l.split() for l in text.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if not rows or any(len(r) != 2 for r in rows):
        raise SystemExit("credentials: expected lines 'name password'")
    return rows


def apply(c, rows):
    pid, pname = SAMPLE_PROJECT
    if c.execute("SELECT 1 FROM project WHERE id=?", (pid,)).fetchone() is None:
        auth.create_project(c, pname, visibility="private", id=pid)
    for name, pw in rows:
        u = c.execute("SELECT id FROM app_user WHERE name=?", (name,)).fetchone()
        if u is None:
            uid = auth.create_user(c, name, pw, "viewer")
        else:  # re-run: same accounts, passwords from the file
            uid = u["id"]
            c.execute("UPDATE app_user SET pw_hash=?, role='viewer', disabled=0 WHERE id=?", (auth.hash_password(pw), uid))
            c.commit()
        auth.add_member(c, pid, uid)
    return {"viewers": len(rows), "project": pid}


def reset_sandbox(c):
    n = c.execute("DELETE FROM sandbox_review").rowcount
    c.commit()
    return {"sandbox_reset": n}


def main(argv=None):
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--new", metavar="FILE")
    g.add_argument("--apply", metavar="FILE", help="credentials file, '-' for stdin")
    g.add_argument("--reset-sandbox", action="store_true")
    ap.add_argument("--db", default=None, help=f"SQLite file (default {auth.DEFAULT_DB})")
    a = ap.parse_args(argv)
    if a.new:
        r = new(a.new)
    elif a.apply:
        text = sys.stdin.read() if a.apply == "-" else Path(a.apply).read_text()
        r = apply(auth.connect(a.db), parse(text))
    else:
        r = reset_sandbox(auth.connect(a.db))
    print(" ".join(f"{k}={v}" for k, v in r.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
