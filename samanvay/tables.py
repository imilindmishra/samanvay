"""Table engine: PyMuPDF `find_tables` primary, pdfplumber second opinion, header merge, stitching.

extract_tables(path) -> (tables, stats). Each Table carries page(s), bbox, row bboxes, header, rows and a
dual-extractor cell agreement (None + reason when the second opinion is unavailable). Never raises on bad input.
"""
import contextlib, json, re, signal, threading
from dataclasses import dataclass, field

import pymupdf

NUMERIC = re.compile(r"^[\s(]*[-+]?(\d[\d,]*)(\.\d+)?\s*(%|m|km|mm|nos?\.?)?[\s)]*$|^\d{1,3}\s*\+\s*\d{3}(\.\d+)?$", re.I)


class PageTimeout(BaseException):  # BaseException: libraries with "except Exception" cannot swallow it
    pass


@contextlib.contextmanager
def time_cap(seconds):
    """Per-page time cap: SIGALRM on POSIX main thread; no cap elsewhere (worker processes are capped by RLIMIT)."""
    if not seconds or threading.current_thread() is not threading.main_thread() or not hasattr(signal, "SIGALRM"):
        yield
        return

    def _raise(*_):
        raise PageTimeout()
    old = signal.signal(signal.SIGALRM, _raise)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def norm(c):
    return re.sub(r"\s+", " ", (c or "")).strip().lower()


def clean(c):
    return re.sub(r"\s+", " ", c).strip() if c else ""


def iou(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def is_numeric(c):
    return bool(c) and bool(NUMERIC.match(c))


def is_header_row(row):
    vals = [c for c in row if c]
    if not vals:
        return False
    return sum(not is_numeric(c) for c in vals) / len(vals) >= 0.6


@dataclass
class Table:
    page: int                      # 1-based first page
    bbox: tuple
    raw: list                      # rows as extracted (None for spanned cells)
    row_bboxes: list
    header: list = field(default_factory=list)
    header_rows: int = 0
    agreement: float = None
    reason: str = ""
    pages: list = field(default_factory=list)   # [(page, first_row_index)] for stitched tables
    cells_compared: int = 0
    cells_equal: int = 0
    cells: list = None             # per row, per column: cell rectangle (None where a spanned cell covers it)
    filled: dict = field(default_factory=dict)  # (raw row, col) -> text of a merged cell above (fill_merged_down)

    @property
    def ncols(self):
        return max((len(r) for r in self.raw), default=0)

    @property
    def body(self):
        f = self.filled     # body rows see merged text cells filled down; raw (and table_cell) stay as printed
        return [[clean(f.get((i, j), c)) for j, c in enumerate(r)]
                for i, r in enumerate(self.raw[self.header_rows:], self.header_rows)]

    def records(self):
        """Body rows as dicts keyed by merged header (col index when no header)."""
        keys = self.header or [f"c{i}" for i in range(self.ncols)]
        out = []
        for r in self.body:
            out.append({keys[i] if i < len(keys) else f"c{i}": v for i, v in enumerate(r)})
        return out

    def row_page(self, body_index):
        """(page, bbox) of a body row, for evidence."""
        i = body_index + self.header_rows
        page = self.page
        for p, first in self.pages:
            if i >= first:
                page = p
        return page, self.row_bboxes[i] if i < len(self.row_bboxes) else self.bbox


def merge_header(rows):
    """Multi-row header merge; spanned (None) cells inherit from the left."""
    n = max(len(r) for r in rows)
    filled = []
    for r in rows:
        cur, out = "", []
        for j in range(n):
            v = r[j] if j < len(r) else None
            if v is None:
                v = cur
            else:
                cur = v
            out.append(clean(v))
        filled.append(out)
    hdr = []
    for j in range(n):
        parts = []
        for r in filled:
            if r[j] and (not parts or parts[-1] != r[j]):
                parts.append(r[j])
        hdr.append(" ".join(parts))
    return hdr


def detect_header(t, max_rows=3):
    k = 0
    while k < min(max_rows, len(t.raw) - 1) and is_header_row([clean(c) for c in t.raw[k]]):
        k += 1
    t.header_rows = k
    t.header = merge_header(t.raw[:k]) if k else []


def _mu_tables(doc, pno):
    out = []
    for tb in doc[pno].find_tables().tables:
        raw = tb.extract()
        if raw and max(len(r) for r in raw) >= 2:
            out.append((tuple(tb.bbox), raw, [tuple(r.bbox) for r in tb.rows],
                        [[tuple(c) if c else None for c in r.cells] for r in tb.rows]))
    return out


def _forked(fn, seconds):
    """Run fn() in a forked child with a hard wall-clock cap (SIGKILL); POSIX only.
    Long C-level calls ignore Python signals, so drawings with huge vector content need this."""
    import os, pickle, select, time
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        try:
            data = pickle.dumps(("ok", fn()))
        except BaseException as e:
            data = pickle.dumps(("err", type(e).__name__))
        with os.fdopen(w, "wb") as f:
            f.write(data)
        os._exit(0)
    os.close(w)
    buf, deadline = b"", time.monotonic() + seconds
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([r], [], [], left)[0]:
                os.kill(pid, 9)
                raise PageTimeout()
            chunk = os.read(r, 1 << 20)
            if not chunk:
                break
            buf += chunk
    finally:
        os.close(r)
        os.waitpid(pid, 0)
    kind, val = pickle.loads(buf) if buf else ("err", "no_output")
    if kind != "ok":
        raise RuntimeError(val)
    return val


def _plumber_tables(pp_doc, pno):
    page = pp_doc.pages[pno]
    return [(tuple(tb.bbox), tb.extract()) for tb in page.find_tables()]


def _agree(t, theirs):
    best, bj = 0.0, None
    for j, (bb, _) in enumerate(theirs):
        v = iou(t.bbox, bb)
        if v > best:
            best, bj = v, j
    if bj is None or best < 0.5:
        return None
    other = theirs[bj][1]
    cmp_ = eq = 0
    for ra, rb in zip(t.raw, other):
        for ca, cb in zip(ra, rb):
            if ca is None and cb is None:
                continue
            cmp_ += 1
            eq += norm(ca) == norm(cb)
    return cmp_, eq


def extract_tables(path, pages=None, second_opinion=True, page_cap=20, stitch=True, hard_cap=False):
    stats = {"pages": 0, "tables": 0, "timeouts": 0, "errors": 0, "matched": 0, "cells_compared": 0,
             "cells_equal": 0, "second_opinion_unavailable": 0, "stitched": 0}
    tables = []
    try:
        doc = pymupdf.open(path)
    except Exception:
        stats["errors"] += 1
        return tables, stats
    pp = None
    if second_opinion:
        try:
            import pdfplumber
            pp = pdfplumber.open(path)
        except Exception:
            pp = None
    plist = range(doc.page_count) if pages is None else [p for p in pages if 0 <= p < doc.page_count]
    for pno in plist:
        stats["pages"] += 1
        try:
            if hard_cap and hasattr(__import__("os"), "fork"):
                found = _forked(lambda: _mu_tables(doc, pno), page_cap)
            else:
                with time_cap(page_cap):
                    found = _mu_tables(doc, pno)
            page_tables = [Table(page=pno + 1, bbox=bb, raw=raw, row_bboxes=rb, pages=[(pno + 1, 0)],
                                 cells=cl[0] if cl else None) for bb, raw, rb, *cl in found]
        except PageTimeout:
            stats["timeouts"] += 1
            continue
        except Exception:
            stats["errors"] += 1
            continue
        theirs, why = None, ""
        if pp is None:
            why = "second_opinion_unavailable"
        else:
            try:
                with time_cap(page_cap):
                    theirs = _plumber_tables(pp, pno)
            except (Exception, PageTimeout):  # PageTimeout is a BaseException: a slow second opinion must not escape
                why = "second_opinion_unavailable"
        for t in page_tables:
            detect_header(t)
            if theirs is None:
                t.agreement, t.reason = None, why
                stats["second_opinion_unavailable"] += 1
            else:
                r = _agree(t, theirs)
                if r is None:
                    t.agreement, t.reason = None, "no_matching_table"
                else:
                    t.cells_compared, t.cells_equal = r
                    t.agreement = (r[1] / r[0]) if r[0] else None
                    stats["matched"] += 1
                    stats["cells_compared"] += r[0]
                    stats["cells_equal"] += r[1]
            fill_merged_down(t)    # after the second-opinion compare: agreement counts the cells as printed
        stats["tables"] += len(page_tables)
        tables.extend(page_tables)
    if pp is not None:
        try:
            pp.close()
        except Exception:
            pass
    doc.close()
    if stitch:
        tables, n = stitch_tables(tables)
        stats["stitched"] = n
    for t in tables:   # store_row stores every table of this parse into table_cell, not only the rows it names
        t.siblings = tables
    return tables, stats


TEXT_CELL = re.compile(r"[^\W\d_]{3}")


def _has_digit(row):
    return any(c and re.search(r"\d", c) for c in row)


def fill_merged_down(t):
    """Record (t.filled, read by t.body) a vertically merged cell's text for the data rows it spans (one cell
    rectangle reaching below the top of the next row(s)), so a remark or type merged over several rows reaches every
    row. Only where the geometry shows the span (an ordinary empty cell is "" and stays empty); only text cells
    (letters, no digit): a merged number (quantity, length) is not copied, so no total counts it twice; only data
    rows: source and target at or below the first row holding a digit (chainage, number, serial) and below the
    engine's header, target holding a digit itself, so no header cell (however many header rows) is filled.
    t.raw is not changed: readers of raw cells (table_cell, summary tables read cell by cell) see the page as printed."""
    if not t.cells:
        return
    n = min(len(t.raw), len(t.cells))
    first = max(t.header_rows, next((i for i in range(n) if _has_digit(t.raw[i])), n))
    for i in range(first + 1, n):
        tops = [c[1] for c in t.cells[i] if c]
        if not tops or not _has_digit(t.raw[i]):
            continue
        for j, v in enumerate(t.raw[i]):
            if v is not None:
                continue
            k = i - 1      # the cell above that covers this slot (rows in between are covered by it too)
            while k >= first and j < len(t.cells[k]) and t.cells[k][j] is None:
                k -= 1
            box = t.cells[k][j] if k >= first and j < len(t.cells[k]) else None
            src = t.raw[k][j] if box and j < len(t.raw[k]) else None
            if src and box[3] > min(tops) + 1 and TEXT_CELL.search(src) and not re.search(r"\d", src):
                t.filled[(i, j)] = src


def stitch_tables(tables):
    """Join a table that continues on the next page (same column count; header repeated or absent)."""
    out, n = [], 0
    for t in tables:
        prev = out[-1] if out else None
        last_page = prev.pages[-1][0] if prev else None
        if (prev and t.page == last_page + 1 and t.ncols == prev.ncols and prev.ncols >= 2
                and is_first_on_page(t, tables) and is_last_on_page(prev, tables, last_page)
                and (not t.header_rows or [norm(h) for h in t.header] == [norm(h) for h in prev.header]
                     or not prev.header_rows)):
            start = len(prev.raw)
            rows = t.raw[t.header_rows:] if prev.header_rows else t.raw
            rbs = t.row_bboxes[t.header_rows:] if prev.header_rows else t.row_bboxes
            drop = t.header_rows if prev.header_rows else 0
            prev.filled.update({(i - drop + start, j): v for (i, j), v in t.filled.items() if i >= drop})
            prev.raw = prev.raw + rows
            prev.row_bboxes = prev.row_bboxes + rbs
            prev.pages.append((t.page, start))
            prev.cells_compared += t.cells_compared
            prev.cells_equal += t.cells_equal
            if prev.cells_compared:
                prev.agreement = prev.cells_equal / prev.cells_compared
            n += 1
            continue
        out.append(t)
    return out, n


def is_first_on_page(t, tables):
    return all(o.bbox[1] >= t.bbox[1] for o in tables if o.page == t.page)


def is_last_on_page(t, tables, page):
    last = [o for o in tables if o.page == page]
    if not last:
        return True
    lowest = max(last, key=lambda o: o.bbox[3])
    return lowest is t or (t.pages[-1][0] == page and lowest.bbox[3] <= t.row_bboxes[-1][3] + 1)


def cell_num(s):
    """Whole-cell number ('1,450' / '-2.5' / '12 %') as float, else None."""
    m = re.fullmatch(r"\(?([-+]?\d[\d,]*(?:\.\d+)?)\s*%?\)?", s or "")
    return float(m.group(1).replace(",", "")) if m else None


def store_cells(c, doc_id, tabs):
    """Every non-empty cell of every table in tabs (one parse of one document) into table_cell, once per table.
    Table ids are (first page, order among tables starting on that page), so separate parses of one document
    (schedule sections of a combined PDF) do not collide; a table already stored is skipped. Returns cells written."""
    n, seen = 0, {}
    for t in tabs:
        k = seen[t.page] = seen.get(t.page, -1) + 1
        if c.execute("SELECT 1 FROM table_cell WHERE doc_id=? AND tpage=? AND tbl=? LIMIT 1",
                     (doc_id, t.page, k)).fetchone():
            continue
        rows = []
        for i, r in enumerate(t.raw):
            page = t.row_page(i - t.header_rows)[0]
            for j, v in enumerate(r):
                v = clean(v)
                if v:
                    rows.append((doc_id, t.page, k, i, j, page, t.header[j] if j < len(t.header) else "", v, cell_num(v)))
        c.executemany("INSERT OR IGNORE INTO table_cell (doc_id, tpage, tbl, row_no, col_no, page, header, text, num)"
                      " VALUES (?,?,?,?,?,?,?,?,?)", rows)
        n += len(rows)
    return n


def store_row(c, doc_id, table, body_index, extractor="tables", section=None):
    """Insert one extract for a body row (page + row bbox + agreement); returns the extract id. The first row stored
    from a parse also stores every cell of that parse (store_cells), so all schedule extractors fill table_cell."""
    from samanvay import db
    if not c.execute("SELECT 1 FROM table_cell WHERE doc_id=? AND tpage=? LIMIT 1", (doc_id, table.page)).fetchone():
        store_cells(c, doc_id, getattr(table, "siblings", None) or [table])
    page, bb = table.row_page(body_index)
    text = " | ".join(v for v in table.body[body_index] if v)[:500]
    return db.insert_extract(c, doc_id=doc_id, page=page, section=section, bbox=json.dumps([round(x, 1) for x in bb]),
                             extractor=extractor, agreement=table.agreement, text=text)
