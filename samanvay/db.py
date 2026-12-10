"""SQLite store with provenance (stdlib sqlite3)."""
import json, sqlite3
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")


def connect(path=":memory:"):
    c = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    if str(path) != ":memory:":
        c.execute("PRAGMA journal_mode = WAL")
    c.executescript(SCHEMA.read_text())
    return c


def _insert(c, table, **kw):
    kw = {k: (json.dumps(v) if isinstance(v, (dict, list, tuple)) else v) for k, v in kw.items()}
    if not kw:
        return c.execute(f"INSERT INTO {table} DEFAULT VALUES").lastrowid
    cols = ",".join(kw)
    cur = c.execute(f"INSERT INTO {table} ({cols}) VALUES ({','.join('?' * len(kw))})", list(kw.values()))
    return cur.lastrowid


def insert_run(c, **kw): return _insert(c, "run", **kw)
def insert_document(c, **kw): return _insert(c, "document", **kw)
def insert_page(c, **kw): return _insert(c, "page", **kw)
def insert_extract(c, **kw): return _insert(c, "extract", **kw)
def insert_fact(c, **kw): return _insert(c, "fact", **kw)
def insert_finding(c, **kw): return _insert(c, "finding", **kw)
def insert_evidence(c, **kw): return _insert(c, "evidence", **kw)


def insert_rule(c, **kw):
    kw = {k: (json.dumps(v) if isinstance(v, (dict, list, tuple)) else v) for k, v in kw.items()}
    c.execute(f"INSERT OR REPLACE INTO rule ({','.join(kw)}) VALUES ({','.join('?' * len(kw))})", list(kw.values()))
    return kw["id"]


def insert_review(c, **kw): return _insert(c, "review", **kw)


def add_fact(c, doc_id, entity, attribute, value, *, page=None, bbox=None, extractor="", agreement=None,
             section=None, sheet=None, cell=None, text=None, chainage_m=None, struct=None, unit=None,
             confidence=1.0, source_role=None):
    """One extract + one fact, the common case for extractors."""
    ex = insert_extract(c, doc_id=doc_id, page=page, section=section, sheet=sheet, cell=cell,
                        bbox=json.dumps(bbox) if bbox else None, extractor=extractor, agreement=agreement, text=text)
    return insert_fact(c, extract_id=ex, entity=entity, key_chainage_m=chainage_m, key_struct=struct,
                       attribute=attribute, value=None if value is None else str(value), unit=unit,
                       confidence=confidence, source_role=source_role)


def facts_for(c, entity=None, attribute=None, source_role=None):
    q = ("SELECT f.*, e.doc_id, e.page, e.bbox, e.sheet, e.cell, e.section, e.extractor, e.agreement, e.text,"
         " d.role AS doc_role, d.rel_path FROM fact f LEFT JOIN extract e ON e.id=f.extract_id"
         " LEFT JOIN document d ON d.id=e.doc_id WHERE 1=1")
    args = []
    for col, v in (("f.entity", entity), ("f.attribute", attribute), ("f.source_role", source_role)):
        if v is not None:
            q += f" AND {col}=?"; args.append(v)
    return c.execute(q + " ORDER BY f.key_chainage_m, f.id", args).fetchall()


def tables(c):
    return sorted(r[0] for r in c.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'"))
