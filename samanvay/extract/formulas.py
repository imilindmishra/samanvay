"""Formula-pattern checks on cost-estimate workbooks (C06-SUM / C06-LINK / C06-LABEL read these facts).

Formulas are read with openpyxl data_only=False, cached values with data_only=True (estimate.read_sheets).
- sum_short: `=SUM(X10:X20)` (one same-sheet column range) that stops short of numeric rows of that column right
  below/above the range, up to the next blank / text / total row (a row labelled Total/Sub-total/Say, or a formula
  that sums or quotes other rows of the same column). A row any formula of the workbook refers to (other than that
  SUM) is in use and not counted: only cells nothing refers to (whole-column/row references and defined names
  included) can be "left out". Rows saying "as per", "BOQ", "check" or "difference" end the walk. Sheets used
  through INDIRECT/OFFSET/INDEX get a sum_short_dynamic fact (uses there cannot all be seen).
- link_outlier: in a column run of >= 4 plain cross-sheet links (`='Sheet'!A1`), >= 3 link sheet X and exactly one
  cell links sheet Y, while other cells of that cell's own row link X and none links Y.
- label_mismatch: a row label stating its composition, "(A+ii+iii)", or its base, "@ 1% on (A)", whose formula
  (same-column references only) adds / multiplies other rows. Codes map to the nearest row above that defines them
  (first cell "(A)" / "ii", or a label ending in "(A)") when it holds an amount in the formula's column; a code
  heading without an amount maps to its one "Total of A" / "Sub-total (A)" row below; labels with a code that maps to
  no row are skipped. A code re-used further up (an older block) does not matter; the check abstains only when, between
  the highest mapped row and the label, a code the label names (or a code of a row the formula adds) is defined twice
  with an amount, or when the formula uses another definition of a code it names (which one is meant is unclear). Sub-totals stand for their
  parts, down to the leaves; equal at any pair of levels = no mismatch.
Each workbook is read once (one pass over the formula and the value views).
"""
import re

from openpyxl.utils import column_index_from_string, range_boundaries

from samanvay import db
from samanvay.extract.estimate import REF, TOTAL, _at, cell_name, formula_text, is_num, read_sheets, refs

ROLES = {"COST_ESTIMATE"}
EXTRACTOR = "formulas"

FACTS = {
    "xl_formula.sum_short": "SUM cell whose range stops short of numeric rows next to it; value = cached SUM, text = formula; key_struct 'Sheet!A1'",
    "xl_formula.sum_short_omitted": "first omitted cell of that SUM; value = sum of the omitted cells, text = omitted range",
    "xl_formula.sum_short_dynamic": "present when the sheet uses, or is reached by, INDIRECT/OFFSET/INDEX: uses cannot all be seen",
    "xl_formula.link_outlier": "cross-sheet link to a different sheet than its column and row siblings; value = sheet it links, text = formula",
    "xl_formula.link_outlier_sibling": "nearest column sibling of that link; value = the sheet the siblings link, text = its formula",
    "xl_formula.label_mismatch": "formula cell whose row label states another composition/base; value = label, text = formula",
    "xl_formula.label_mismatch_detail": "label cell of that row; value = 'label: ... ; formula: ...' (codes mapped to cells)",
    "xl_formula.sums_checked": "number of single-range SUM cells examined (per workbook)",
    "xl_formula.links_checked": "number of plain cross-sheet links in column runs examined",
    "xl_formula.labels_checked": "number of labelled composition/base rows examined",
}

SUM1 = re.compile(r"(?i)^=\+?\s*SUM\(\s*\$?([A-Z]{1,3})\$?(\d+)\s*:\s*\$?([A-Z]{1,3})\$?(\d+)\s*\)\s*$")
AGG = re.compile(r"(?i)\b(SUM|SUBTOTAL|SUMIF|SUMIFS|SUMPRODUCT)\s*\(")
LINK = re.compile(r"^=\+?\s*(?:'(?:[^']|'')+'|[\w.]+)!\$?[A-Z]{1,3}\$?\d+(?::\$?[A-Z]{1,3}\$?\d+)?\s*$")
CODE = r"(?:[A-Z]|[ivx]{1,5}|[IVX]{2,5})"
CODE_CELL = re.compile(rf"^\(?\s*({CODE})\s*\)?\.?$")
COMPOSE = re.compile(rf"\(\s*({CODE}(?:\s*\+\s*{CODE})+)\s*\)")
BASE = re.compile(rf"(?i:\b(?:on|of)\s+)\(\s*({CODE}(?:\s*\+\s*{CODE})*)\s*\)")
WHOLE = re.compile(r"(?<![\w.$:'])(?:(?:'((?:[^']|'')+)'|([A-Za-z_][\w.]*))!)?\$?(?:([A-Z]{1,3}):\$?([A-Z]{1,3})"
                   r"|(\d+):\$?(\d+))(?![\w(:.!])")  # whole columns A:B / whole rows 3:5
DYNAMIC = re.compile(r"(?i)\b(INDIRECT|OFFSET|INDEX)\s*\(")  # references not resolvable from the text
ASIDE = re.compile(r"(?i)as\s+per|\bboq\b|\bcheck|differen")  # a typed comparison row, not a line of the range
TRAIL = re.compile(rf"(?<![\w(])\(\s*({CODE})\s*\)[\s:.\-]*$")  # "Total Civil Cost (A)": the row defines code A
BIG = 10 ** 7
MAX_RANGE = 2000  # ponytail: ranges longer than this are not expanded for label checks


def _same_col_refs(ft, sheet, j):
    """Rows (1-based) a formula refers to when every reference is on this sheet and in column j, else None."""
    rows = []
    for sh, a1 in refs(ft, sheet):
        c0, r0, c1, r1 = range_boundaries(a1)
        if sh != sheet or c0 != c1 or c0 != j + 1 or r1 - r0 > MAX_RANGE:
            return None
        rows += range(r0, r1 + 1)
    return rows or None


def _totalish(rf, rv, r, j, sheet):
    """Row r (0-based) is a total / derived row for column j: a Total/Say label, or an aggregate / same-column quote."""
    if any(isinstance(v, str) and TOTAL.search(v) for v in (rv[r] if r < len(rv) else ())):
        return True
    ft = formula_text(_at(rf, r, j))
    return bool(ft and (AGG.search(ft) or any(r2 != r + 1 for r2 in (_same_col_refs(ft, sheet, j) or ()))))


def _numbering_row(rf, rv, r):
    """A column-numbering row under a header: constants 1, 2, 3, ... (gaps allowed) across the row, no formulas."""
    nums = [v for v in rv[r] if is_num(v)]
    if len(nums) < 3 or any(formula_text(f) for f in rf[r]) or not all(float(v).is_integer() for v in nums):
        return False
    return nums[0] <= 2 and all(0 < b - a <= 2 for a, b in zip(nums, nums[1:]))


def _total_row(rf, rv, r):
    """Row r (0-based) holds totals: a Total/Say label, or every formula / number in it is an aggregate."""
    if any(isinstance(v, str) and TOTAL.search(v) for v in rv[r]):
        return True
    return all(AGG.search(formula_text(f) or "") for f, v in zip(rf[r], rv[r]) if formula_text(f) or is_num(v))


def sum_short(title, rf, rv):
    """[(r, j, formula, cached, col, {row: value})] for single-range SUMs with numeric rows of their column right next
    to the range (candidates: the caller drops rows any other formula refers to)."""
    out = []
    for r, row in enumerate(rf):
        for j, v in enumerate(row):
            m = SUM1.match((formula_text(v) or "").replace(" ", ""))
            if not (m and m.group(1) == m.group(3)):
                continue
            jc, lo, hi = column_index_from_string(m.group(1)) - 1, int(m.group(2)) - 1, int(m.group(4)) - 1
            lo, hi = min(lo, hi), max(lo, hi)
            if (lo <= r <= hi and jc == j) or not _total_row(rf, rv, r):
                continue  # circular, or a SUM copied down a data column
            miss = {}
            for step, start in ((1, hi + 1), (-1, lo - 1)):
                rr = start
                while 0 <= rr < len(rf) and rr != r and is_num(_at(rv, rr, jc)) \
                        and not _totalish(rf, rv, rr, jc, title) and not _numbering_row(rf, rv, rr) \
                        and not any(isinstance(x, str) and ASIDE.search(x) for x in rv[rr]):
                    miss[rr] = _at(rv, rr, jc)
                    rr += step
            if miss:
                out.append((r, j, formula_text(v), _at(rv, r, j), jc, miss))
    return out


def _boxes(text, sheet):
    """(sheet, c0, r0, c1, r1) 0-based of every reference in a formula or defined-name text, whole columns/rows too."""
    out = [(sh, *(x - 1 for x in range_boundaries(a1))) for sh, a1 in refs(text, sheet)]
    for m in WHOLE.finditer(re.sub(r'"[^"]*"', '""', text or "")):
        sh = (m.group(1) or "").replace("''", "'") or m.group(2) or sheet
        if m.group(3):
            a, b = sorted((column_index_from_string(m.group(3)) - 1, column_index_from_string(m.group(4)) - 1))
            out.append((sh, a, 0, b, BIG))
        else:
            a, b = sorted((int(m.group(5)) - 1, int(m.group(6)) - 1))
            out.append((sh, 0, a, BIG, b))
    return out


def _refs_by_sheet(title, rf, used, dynamic):
    """Add every reference of the sheet's formulas to used: {sheet: [((owner sheet, r, j), c0, r0, c1, r1)]} 0-based;
    add to dynamic the sheets whose cells may be reached through INDIRECT / OFFSET / INDEX."""
    for r, row in enumerate(rf):
        for j, v in enumerate(row):
            ft = formula_text(v)
            if not ft:
                continue
            boxes = _boxes(ft, title)
            for sh, *box in boxes:
                used.setdefault(sh, []).append(((title, r, j), *box))
            if DYNAMIC.search(ft):
                dynamic |= {title} | {b[0] for b in boxes}


def _defined_names(path, used):
    """Defined names count as uses of the cells they cover (workbook.xml read as text; no formulas evaluated)."""
    import html, zipfile
    try:
        with zipfile.ZipFile(path) as z:
            xml = z.read("xl/workbook.xml").decode("utf-8", "replace")
    except (KeyError, OSError, zipfile.BadZipFile):
        return
    for i, txt in enumerate(re.findall(r"<definedName\b[^>]*>([^<]*)</definedName>", xml)):
        for sh, *box in _boxes(html.unescape(txt), None):
            if sh:
                used.setdefault(sh, []).append((("#name", i, 0), *box))


def _in_use(used, sheet, rr, cc, owner):
    return any(o != owner and c0 <= cc <= c1 and r0 <= rr <= r1 for o, c0, r0, c1, r1 in used.get(sheet, ()))


def link_outliers(title, rf):
    """[(r, j, formula, Y, (r2, j2) sibling, X)] for a cross-sheet link to a different sheet than its siblings."""
    target = {}
    for r, row in enumerate(rf):
        for j, v in enumerate(row):
            ft = formula_text(v)
            if ft and LINK.match(ft.strip()):
                sh = refs(ft, title)[0][0]
                if sh != title:
                    target[(r, j)] = sh
    row_sheets = {}
    for r, row in enumerate(rf):
        row_sheets[r] = [(j, {sh for sh, _ in refs(formula_text(v) or "", title)} - {title}) for j, v in enumerate(row)]
    out, n = [], 0
    width = max((len(x) for x in rf), default=0)
    for j in range(width):
        run = []
        for r in range(len(rf) + 1):
            v = _at(rf, r, j) if r < len(rf) else "end"
            if (r, j) in target:
                run.append(r)
                continue
            if v is None:
                continue
            if len(run) >= 4:
                n += len(run)
                counts = {}
                for rr in run:
                    counts[target[(rr, j)]] = counts.get(target[(rr, j)], 0) + 1
                x = max(counts, key=counts.get)
                for rr in run:
                    y = target[(rr, j)]
                    if counts[x] < 3 or y == x or counts[y] != 1:
                        continue
                    others = [s for jj, s in row_sheets[rr] if jj != j]
                    if any(x in s for s in others) and not any(y in s for s in others):
                        sib = min((r2 for r2 in run if target[(r2, j)] == x), key=lambda r2: abs(r2 - rr))
                        out.append((rr, j, formula_text(_at(rf, rr, j)), y, (sib, j), x))
            run = []
    return out, n


def _code(v):
    m = CODE_CELL.match(v.strip()) if isinstance(v, str) else None
    return m.group(1) if m else None


def _pure_sum(ft):
    """The formula only adds cell references (=A1+A2, =SUM(A1:A5)+A9)."""
    return not re.sub(r"[=+\s(),]", "", re.sub(r"(?i)\bSUM\b", "", REF.sub("", ft)))


def label_mismatches(title, rf, rv):
    """[(r, j_formula, formula, j_label, label, detail)] for labels whose stated composition/base the formula misses.
    Each side is also compared level by level down: a referenced or named row that is itself a sum (pure-sum formula
    of its column, or a label stating its composition) stands for its parts; equal on any pairing = no mismatch. A stated
    part already contained in a sub-total the formula adds is redundant, not a mismatch (composition labels only).
    Codes resolve to their nearest definition above the label (first cell or a trailing "(A)"). Abstains when two
    definitions (with an amount) of a named code, or of a code of a row the formula adds, lie between the highest
    resolved row and the label, when the formula uses
    another definition of a named code, when the formula adds rows below the label, or when both sides hold the same
    money."""
    codes = {}  # row (1-based) -> code of its first non-empty cell
    for r, row in enumerate(rv):
        first = next((v for v in row if v is not None), None)
        if _code(first):
            codes[r + 1] = _code(first)

    defs = {}  # code -> rows (1-based) that define it (first cell, or a trailing "(A)" in a label)
    for r, row in enumerate(rv):
        own = {codes[r + 1]} if r + 1 in codes else set()
        for v in row:
            m = isinstance(v, str) and TRAIL.search(v.strip())
            if m and not re.search(r"(?i)\b(?:on|of)\s*$", v.strip()[:m.start()]):
                own.add(m.group(1))
        for c in own:
            defs.setdefault(c, []).append(r + 1)

    def value(x, j):  # cached amount of row x in column j: 0 when blank/text, None when a formula has no cached value
        v = _at(rv, x - 1, j)
        return v if is_num(v) else (None if formula_text(_at(rf, x - 1, j)) else 0)

    def amount(x, j):  # row x (1-based) holds a number or a formula in column j
        return is_num(_at(rv, x - 1, j)) or bool(formula_text(_at(rf, x - 1, j)))

    def where(code, below, j):
        """Row of `code` above row `below`: the code's own row when it holds an amount in column j, else (a heading)
        its single part-total row ("Total of A", "Sub-total (A)") before the next heading; None when unsure."""
        rr = max((x for x in defs.get(code, ()) if x < below), default=None)
        if rr is None or amount(rr, j):
            return rr
        nxt = min((x for x in codes if x > rr and not amount(x, j)), default=len(rv) + 1)
        tot = re.compile(r"(?i:\b(?:sub[\s-]*)?total\s*(?:of\s*)?)\(?\s*" + re.escape(code) + r"\s*\)?(?![\w+])")
        hits = [x for x in range(rr + 1, min(nxt, below)) if amount(x, j)
                and any(isinstance(v, str) and tot.search(v) for v in rv[x - 1])]
        return hits[0] if len(hits) == 1 else None

    def stated(r):
        """(label column, label, codes) of row r (0-based): the first text stating a base or a composition."""
        for jl, lab in enumerate(rv[r]):
            m = isinstance(lab, str) and (BASE.search(lab) or COMPOSE.search(lab))
            if m:
                return jl, lab, re.split(r"\s*\+\s*", m.group(1))
        return None

    def parts(row, j):
        """Rows (1-based) that row `row` adds up in column j, or None when it is not a sum."""
        ft = formula_text(_at(rf, row - 1, j))
        rows = _same_col_refs(ft, title, j) if ft and _pure_sum(ft) else None
        if rows and row not in rows:
            return set(rows)
        st = stated(row - 1) if row - 1 < len(rv) else None
        if st and COMPOSE.search(st[1]) and not BASE.search(st[1]):
            at = [where(c, row, j) for c in st[2]]
            if None not in at:
                return set(at)
        return None

    def levels(rows, j):
        """[rows, rows with each sub-total replaced by its parts, ... down to the leaves] (at most 6 levels)."""
        out = [set(rows)]
        while len(out) < 6:
            nxt = set().union(*((parts(x, j) or {x}) for x in out[-1]))
            if nxt == out[-1]:
                break
            out.append(nxt)
        return out

    def same(want, got):  # every stated row used; no other coded row added
        return want <= got and not {x for x in got - want if x in codes}
    out, n = [], 0
    for r, row in enumerate(rv):
        st = stated(r)
        if st is None:
            continue
        jl, lab, want = st
        cell = next(((j, ft, rows) for j in range(len(rf[r]) if r < len(rf) else 0)
                     if (ft := formula_text(_at(rf, r, j))) and (rows := _same_col_refs(ft, title, j))
                     and r + 1 not in rows), None)
        if cell is None:
            continue
        j, ft, rows = cell
        if max(rows) > r + 1:
            continue  # the formula adds rows below its label: unsure
        at = {c: where(c, r + 1, j) for c in want}
        if None in at.values():
            continue
        # nearest-definition scoping: an older block above lo does not matter; within [lo, label) a code the label
        # names or the formula's rows define must be defined once, and the formula must not take another definition
        # of a named code. Codes nothing here refers to (e.g. a sub-item "i" re-used under A and B) do not count.
        lo, f_set = min(at.values()), set(rows)
        named = set(want) | {c for c, xs in defs.items() if f_set & set(xs)}
        if any(sum(lo <= x <= r and amount(x, j) for x in defs[c]) > 1 for c in named) \
                or any(x in f_set and x != at[c] and amount(x, j) for c in want for x in defs.get(c, ())):
            continue
        n += 1
        lab_rows, f_rows = set(at.values()), set(rows)
        ll, fl = levels(lab_rows, j), levels(f_rows, j)
        if any(same(w, g) for w in ll for g in fl):
            continue
        # a stated part already inside a sub-total the formula adds ("B+C+D" where C contains B): the label is only
        # redundant, provided the formula adds nothing the label does not state
        if not BASE.search(lab) and lab_rows - f_rows <= set().union(*fl) and fl[-1] <= set().union(*ll):
            continue
        lv, fv = [value(x, j) for x in lab_rows], [value(x, j) for x in rows]
        if None not in lv + fv and abs(sum(lv) - sum(fv)) <= 0.5:
            continue  # same money either way (e.g. a coded NIL row)
        col = cell_name(1, j)[:-1]
        detail = ("label: " + ", ".join(f"{c}={col}{at[c]}" for c in want) + "; formula: " +
                  ", ".join(f"{col}{rr}" + (f" ({codes[rr]})" if rr in codes else "") for rr in sorted(f_rows)))
        out.append((r, j, ft, jl, lab.strip(), detail))
    return out, n


def extract(c, doc, path):
    stats = {"sums_checked": 0, "links_checked": 0, "labels_checked": 0, "sum_short": 0, "link_outlier": 0,
             "label_mismatch": 0}
    role = doc["role"] or "COST_ESTIMATE"

    def F(attr, value, sheet, cell, struct, text=None):
        db.add_fact(c, doc["id"], "xl_formula", attr, value, sheet=sheet, cell=cell, struct=struct, text=text,
                    extractor=EXTRACTOR, source_role=role)
    used, cand, dynamic = {}, [], set()
    _defined_names(path, used)
    for title, _state, rf, rv in read_sheets(path):
        _refs_by_sheet(title, rf, used, dynamic)
        stats["sums_checked"] += sum(1 for row in rf for v in row if SUM1.match((formula_text(v) or "").replace(" ", "")))
        cand += [(title, *x) for x in sum_short(title, rf, rv)]
        found, n = link_outliers(title, rf)
        stats["links_checked"] += n
        for r, j, ft, y, (r2, j2), x in found:
            key = f"{title}!{cell_name(r + 1, j)}"
            F("link_outlier", y, title, cell_name(r + 1, j), key, ft[:200])
            F("link_outlier_sibling", x, title, cell_name(r2 + 1, j2), key, (formula_text(_at(rf, r2, j2)) or "")[:200])
            stats["link_outlier"] += 1
        found, n = label_mismatches(title, rf, rv)
        stats["labels_checked"] += n
        for r, j, ft, jl, lab, detail in found:
            key = f"{title}!{cell_name(r + 1, j)}"
            F("label_mismatch", lab[:200], title, cell_name(r + 1, j), key, ft[:200])
            F("label_mismatch_detail", detail[:300], title, cell_name(r + 1, jl), key)
            stats["label_mismatch"] += 1
    for title, r, j, ft, cached, jc, vals in cand:  # rows any other formula refers to are in use, not left out
        miss = sorted(rr for rr in vals if not _in_use(used, title, rr, jc, (title, r, j)))
        if not miss or not sum(vals[rr] for rr in miss):
            continue
        key = f"{title}!{cell_name(r + 1, j)}"
        rng = ", ".join(cell_name(a + 1, jc) + (f":{cell_name(b + 1, jc)}" if b > a else "") for a, b in _spans(miss))
        F("sum_short", cached, title, cell_name(r + 1, j), key, ft[:200])
        F("sum_short_omitted", round(sum(vals[rr] for rr in miss), 6), title, cell_name(miss[0] + 1, jc), key, rng)
        if title in dynamic:
            F("sum_short_dynamic", 1, title, cell_name(r + 1, j), key, "INDIRECT/OFFSET/INDEX on or into this sheet")
        stats["sum_short"] += 1
    for k in ("sums_checked", "links_checked", "labels_checked"):
        F(k, stats[k], None, None, None)
    c.commit()
    return stats


def _spans(rows):
    """[3,4,5,9] -> [(3,5),(9,9)]"""
    out = []
    for x in rows:
        if out and x == out[-1][1] + 1:
            out[-1] = (out[-1][0], x)
        else:
            out.append((x, x))
    return out
