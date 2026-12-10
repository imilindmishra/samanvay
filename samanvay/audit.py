"""Hash-chained review log (T-30).

Each review row stores prev_hash (the hash of the row before it, '' for the first) and
hash = sha256(prev_hash + canonical JSON of the row's content). The table is append-only by trigger
(schema.sql); this chain makes edits that bypass the triggers detectable.
# ponytail: truncating the newest rows is not detectable from the chain alone; anchor the head hash in exports if needed.

    python -m samanvay verify-audit --db PATH   → ok=1 rows=N   (or ok=0 rows=N bad_id=K, exit 1)
"""
import hashlib, json
from datetime import datetime, timezone

FIELDS = ("finding_id", "officer", "verdict", "reason", "new_severity", "ts")
TABLES = ("review", "sandbox_review")  # sandbox_review (web/schema_app.sql): viewers' practice decisions, own chain


def canonical(row):
    return json.dumps({k: row[k] for k in FIELDS}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def row_hash(prev_hash, row):
    return hashlib.sha256(((prev_hash or "") + canonical(row)).encode()).hexdigest()


def append_review(c, finding_id, officer, verdict, reason=None, new_severity=None, ts=None, table="review"):
    """Append one review row to the chain of `table`; returns its id. Commits."""
    assert table in TABLES
    row = {"finding_id": int(finding_id), "officer": officer, "verdict": verdict, "reason": reason,
           "new_severity": new_severity, "ts": ts or datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")  # serialise writers so two rows never share a prev_hash
    try:
        last = c.execute(f"SELECT hash FROM {table} ORDER BY id DESC LIMIT 1").fetchone()
        prev = last[0] if last else ""
        rid = c.execute(
            f"INSERT INTO {table} (finding_id, officer, verdict, reason, new_severity, ts, prev_hash, hash)"
            " VALUES (?,?,?,?,?,?,?,?)",
            [*(row[k] for k in FIELDS), prev, row_hash(prev, row)]).lastrowid
        c.commit()
        return rid
    except Exception:
        c.rollback()
        raise


def allow_reopen(c):
    """Stores created before the REOPEN (undo) verdict: widen the verdict CHECK in place. Rows, ids, hashes and the
    append-only triggers are untouched (sqlite.org/lang_altertable.html, the writable_schema way to relax a CHECK)."""
    old, new = "'MODIFY','NOTE')", "'MODIFY','NOTE','REOPEN')"
    names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?)"
                                     " AND instr(sql, ?) > 0", (*TABLES, old))]
    if not names:
        return
    c.execute("BEGIN IMMEDIATE")
    try:
        v = c.execute("PRAGMA schema_version").fetchone()[0]
        c.execute("PRAGMA writable_schema = ON")
        c.execute(f"UPDATE sqlite_master SET sql = replace(sql, ?, ?) WHERE type='table' AND name IN ({','.join('?' * len(names))})",
                  (old, new, *names))
        c.execute(f"PRAGMA schema_version = {v + 1}")  # every open connection reloads the schema
        c.execute("PRAGMA writable_schema = OFF")
        c.commit()
    except Exception:
        c.rollback()
        c.execute("PRAGMA writable_schema = OFF")
        raise


def verify(c, table="review"):
    """Walk the chain in id order. Returns (ok, rows, first_bad_id or None)."""
    assert table in TABLES
    prev, n = "", 0
    for r in c.execute(f"SELECT id, prev_hash, hash, {', '.join(FIELDS)} FROM {table} ORDER BY id"):
        r = dict(zip(("id", "prev_hash", "hash", *FIELDS), r))
        if (r["prev_hash"] or "") != prev or r["hash"] != row_hash(prev, r):
            return False, n, r["id"]
        prev, n = r["hash"], n + 1
    return True, n, None


def add_args(p):
    p.add_argument("--db", required=True, help="SQLite file holding the review table")


def cli(ns):
    from samanvay import db
    ok, n, bad = verify(db.connect(ns.db))
    print(f"ok={int(ok)} rows={n}" + ("" if ok else f" bad_id={bad}"))
    return 0 if ok else 1
