"""Accounts, sessions, projects and membership (T-28). Stdlib only.

From code:
    c = connect(path)
    uid = create_user(c, "officer1", "a long password", "officer")
    pid = create_project(c, "Demo corridor", owner_id=uid, visibility="public-demo")
    add_member(c, pid, other_uid)
CLI: python -m samanvay user add NAME --role viewer [--password-stdin]   (random password printed if not given)
     python -m samanvay user list
"""
import hashlib, hmac, os, secrets, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from samanvay import db

SCHEMA_APP = Path(__file__).with_name("schema_app.sql")
DEFAULT_DB = os.environ.get("SAMANVAY_DB") or str(Path(__file__).resolve().parents[2] / "data" / "samanvay.db")
ROLES = ("admin", "officer", "viewer")
SESSION_HOURS = 12
_N, _R, _P = 2 ** 14, 8, 1  # scrypt cost (16 MB per hash)


def connect(path=None):
    path = path or DEFAULT_DB
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    c = db.connect(path)
    c.executescript(SCHEMA_APP.read_text())
    return c


def _now():
    return datetime.now(timezone.utc)


# --- passwords ---------------------------------------------------------------
def hash_password(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${h.hex()}"


def verify_password(pw, stored):
    try:
        _, n, r, p, salt, h = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=len(h) // 2)
        return hmac.compare_digest(got.hex(), h)
    except (ValueError, AttributeError):
        return False


_DUMMY = hash_password(secrets.token_hex(8))


# --- users -------------------------------------------------------------------
def create_user(c, name, password, role="officer"):
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    if len(password) < 10:
        raise ValueError("password must be at least 10 characters")
    uid = c.execute("INSERT INTO app_user (name, role, pw_hash, created) VALUES (?,?,?,?)",
                    (name, role, hash_password(password), _now().isoformat())).lastrowid
    c.commit()
    return uid


def authenticate(c, name, password):
    u = c.execute("SELECT * FROM app_user WHERE name=? AND disabled=0", (name,)).fetchone()
    ok = verify_password(password, u["pw_hash"] if u else _DUMMY)  # same cost whether or not the user exists
    return u if (u and ok) else None


# --- sessions ----------------------------------------------------------------
def _sid_hash(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


def new_session(c, user_id):
    """Returns (raw session id for the cookie, csrf token)."""
    raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    now = _now()
    c.execute("DELETE FROM app_session WHERE expires < ?", (now.isoformat(),))
    c.execute("INSERT INTO app_session VALUES (?,?,?,?,?)",
              (_sid_hash(raw), user_id, csrf, now.isoformat(), (now + timedelta(hours=SESSION_HOURS)).isoformat()))
    c.commit()
    return raw, csrf


def session_user(c, raw):
    """User row joined with its session's csrf, or None if missing/expired."""
    if not raw:
        return None
    return c.execute("SELECT u.id, u.name, u.role, s.csrf FROM app_session s JOIN app_user u ON u.id=s.user_id"
                     " WHERE s.id_hash=? AND s.expires > ? AND u.disabled=0",
                     (_sid_hash(raw), _now().isoformat())).fetchone()


def end_session(c, raw):
    c.execute("DELETE FROM app_session WHERE id_hash=?", (_sid_hash(raw or ""),))
    c.commit()


# --- projects ----------------------------------------------------------------
def create_project(c, name, owner_id=None, visibility="private", id=None):
    pid = id or secrets.token_hex(6)
    c.execute("INSERT INTO project (id, name, owner_id, visibility, created) VALUES (?,?,?,?,?)",
              (pid, name, owner_id, visibility, _now().isoformat()))
    if owner_id:
        c.execute("INSERT OR IGNORE INTO membership VALUES (?,?)", (pid, owner_id))
    c.commit()
    return pid


def add_member(c, project_id, user_id):
    c.execute("INSERT OR IGNORE INTO membership VALUES (?,?)", (project_id, user_id))
    c.commit()


def is_member(c, project_id, user):
    if user is None:
        return False
    if user["role"] == "admin":
        return True
    return c.execute("SELECT 1 FROM membership WHERE project_id=? AND user_id=?",
                     (project_id, user["id"])).fetchone() is not None


# --- CLI: python -m samanvay user ... ----------------------------------------
def add_args(p):
    p.add_argument("action", choices=["add", "list"])
    p.add_argument("name", nargs="?")
    p.add_argument("--role", choices=ROLES, default="officer")
    p.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    p.add_argument("--db", default=None, help=f"SQLite file (default {DEFAULT_DB})")


def cli(ns):
    c = connect(ns.db)
    if ns.action == "list":
        for u in c.execute("SELECT name, role, disabled FROM app_user ORDER BY name"):
            print(f"{u['name']}\t{u['role']}\t{'disabled' if u['disabled'] else 'active'}")
        return 0
    if not ns.name:
        print("user add needs NAME", file=sys.stderr)
        return 2
    pw = sys.stdin.readline().rstrip("\n") if ns.password_stdin else secrets.token_urlsafe(12)
    create_user(c, ns.name, pw, ns.role)
    print(f"created user={ns.name} role={ns.role}" + ("" if ns.password_stdin else f" password={pw}"))
    return 0
