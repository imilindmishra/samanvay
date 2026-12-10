"""Shared helpers for schedule-table extractors (Sch A, C, D, TCS schedule).

load() runs the table engine, re-splits header/body at the first data row (the engine's header test
absorbs text-heavy data rows such as junction lists) and attaches the heading text printed above each
table (section titles like "5. Truck Lay Byes" decide what a table holds). Rows are emitted as one
extract (page + row bbox) carrying several facts.
"""
import argparse, functools, os, re, sys

import pymupdf

from samanvay import chainage, db, tables

SERIAL = re.compile(r"^\(?\d{1,3}[.)]?$")
REF = re.compile(r"(?i)\b(as\s+per|as\s+specified|specified\s+in|given\s+in|provided\s+in|mention\w*\s+in|refer)\b")
TOTAL = re.compile(r"(?i)\btotal\b")
HEADER_WORDS = {"from", "to", "nos.", "lhs", "rhs", "left", "right", "km", "(km)", "(m)"}
NUM = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def num(s):
    """First number in s as float (commas dropped), or None."""
    m = NUM.search(s or "")
    return float(m.group(0).replace(",", "")) if m else None


def is_data_row(row, k):
    cells = [tables.clean(c) for c in row if c]
    if any(chainage.parse(c) for c in cells):
        return True
    if any(c.lower() in HEADER_WORDS for c in cells):
        return False
    if any(tables.is_numeric(c) for c in cells) or (cells and SERIAL.match(cells[0])):
        return True
    return k >= 1 and any(re.search(r"\d", c) for c in cells)


def resplit(t, max_rows=5):
    """Header = rows before the first data row (at most max_rows); else keep the engine's split."""
    for k, row in enumerate(t.raw[:max_rows + 1]):
        if is_data_row(row, k):
            t.header_rows = k
            t.header = tables.merge_header(t.raw[:k]) if k else []
            return


def running_lines(doc):
    """Lines repeated on at least half the pages (running page header/footer)."""
    from collections import Counter
    cnt = Counter()
    for p in doc:
        cnt.update({l.strip() for l in p.get_text().splitlines() if l.strip()})
    return {l for l, n in cnt.items() if doc.page_count >= 2 and n >= max(2, doc.page_count / 2)}


def heading_above(doc, t, all_tabs, running=(), chars=400):
    page = doc[t.page - 1]
    top = t.bbox[1]
    floor = max([o.bbox[3] for o in all_tabs if o is not t and o.page == t.page and o.bbox[3] <= top + 1] or [0])
    lines = page.get_text("text", clip=pymupdf.Rect(0, floor, page.rect.width, top)).splitlines()
    lines = [l.strip() for l in lines if l.strip() and l.strip() not in running and not l.strip().isdigit()]
    return re.sub(r"\s+", " ", " ".join(lines))[-chars:]


def load(path, pages=None):
    """(tables, stats). Each table gets .heading; a table with no text above it inherits the previous heading.
    Cached for the last two (file, pages, mtime): sch_b / sch_cd / ranges read the same schedule. Callers must not
    modify the returned tables."""
    try:
        mt = os.stat(path).st_mtime_ns
    except OSError:
        mt = None
    return _load(str(path), tuple(pages) if pages is not None else None, mt)


@functools.lru_cache(maxsize=2)   # ponytail: whole-file cache, fine for one package at a time per process
def _load(path, pages, _mtime):
    pages = list(pages) if pages is not None else None
    tabs, st = tables.extract_tables(str(path), pages=pages)
    try:
        doc = pymupdf.open(str(path))
    except Exception:
        return [], st
    running, prev = running_lines(doc), ""
    for t in tabs:
        resplit(t)
        h = heading_above(doc, t, tabs, running)
        t.heading = h if len(re.sub(r"[^A-Za-z]", "", h)) >= 3 else prev
        prev = t.heading
    doc.close()
    return tabs, st


def hdr(t):
    return " | ".join(t.header).lower()


def col(t, *keys, exclude=()):
    """First column whose header contains any key (lowercase substring) and none of exclude."""
    for j, h in enumerate(t.header):
        hl = h.lower()
        if any(k in hl for k in keys) and not any(x in hl for x in exclude):
            return j
    return None


def ch_cols(t):
    """Chainage columns: header says chainage/from/to, or >=30 % of the column's non-empty cells parse."""
    out = []
    for j in range(t.ncols):
        cells = [r[j] for r in t.body if j < len(r) and r[j]]
        hits = sum(1 for c in cells if chainage.parse(c))
        h = t.header[j].lower() if j < len(t.header) else ""
        if hits and (hits >= 0.3 * len(cells) or re.search(r"chainage|\bch\b|\bfrom\b|\bto\b|location", h)):
            out.append(j)
    return out


def row_chainages(row, cols):
    out = []
    for j in cols:
        if j < len(row):
            out += chainage.find_all(row[j])
    return out


def cell(row, j):
    return row[j] if j is not None and j < len(row) else ""


def skip_row(row, cols=()):
    """Empty / 'Nil' / pure-text (no digit) / leaked header rows, and continuation fragments (no serial, no
    chainage cell: e.g. a second deck width printed on its own line) are not data rows."""
    vals = [v for v in row if v]
    if not vals or vals[0].lower().startswith("nil") or not any(re.search(r"\d", v) for v in vals):
        return True
    if any(v.lower() in HEADER_WORDS for v in vals) and not any(chainage.parse(v) for v in vals):
        return True
    return bool(cols) and not row[0] and not any(cell(row, j) for j in cols)


def emit(c, doc, t, i, entity, attrs, *, extractor, chainage_m=None, struct=None, section=None):
    """One extract for body row i, one fact per attrs item. attrs: {attribute: value | (value, unit)}."""
    ex = tables.store_row(c, doc["id"], t, i, extractor=extractor, section=section)
    n = 0
    for a, v in attrs.items():
        v, unit = v if isinstance(v, tuple) else (v, None)
        if v is None or v == "":
            continue
        db.insert_fact(c, extract_id=ex, entity=entity, key_chainage_m=chainage_m, key_struct=struct, attribute=a,
                       value=str(v), unit=unit, confidence=1.0 if t.agreement is None else round(t.agreement, 3),
                       source_role=doc["role"])
        n += 1
    return n


def page_list(spec):
    """'3-10,12' -> 0-based page indexes."""
    if not spec:
        return None
    out = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += range(int(a) - 1, int(b or a))
    return out


def cli(module, role):
    """Standalone run: python -m samanvay.extract.<name> --pdf FILE [--pages 3-10] --summary."""
    from samanvay.agg import fmt
    ap = argparse.ArgumentParser(prog=f"samanvay.extract.{module.__name__.rsplit('.', 1)[-1]}")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--pages")
    ap.add_argument("--role", default=role)
    ap.add_argument("--summary", action="store_true")
    ns = ap.parse_args()
    c = db.connect(":memory:")
    doc_id = db.insert_document(c, sha256="-", rel_path="input.pdf", role=ns.role)
    doc = c.execute("SELECT * FROM document WHERE id=?", (doc_id,)).fetchone()
    st = module.extract(c, doc, ns.pdf, pages=page_list(ns.pages))
    for k, v in st.items():
        if isinstance(v, (int, float)):
            print(f"{k}={fmt(v)}")
    if not ns.summary:
        for f in db.facts_for(c):
            print(f["entity"], f["attribute"], f["value"], f["key_chainage_m"], f["page"], sep="\t")
    return 0


if __name__ == "__main__":
    sys.exit(0)
