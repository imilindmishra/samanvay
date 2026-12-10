"""Generic range tables (T-60): any Schedule C/D table with a From and a To chainage column becomes `range_row` facts,
whatever the table is about, so C42 can check its arithmetic without a list of table types.

A From column is the first column whose header says 'from' and whose cells mostly parse as chainages; the To column
is the next such column. Length is the first later column whose header says 'length'; its unit is the header's
'(km)' / '(m)', else the unit under which more rows agree with To - From. A row whose text says 'total' gives
`stated_total_m`. `group` = the row's side and type cells, so separate LHS/RHS or item lists are not compared.
"""
import re, sys

from samanvay import chainage
from samanvay.extract import schedtab as S

ROLES = {"SCHEDULE_C", "SCHEDULE_D"}   # Schedule B range tables are sch_b's; Schedule A lengths are feature lengths
EXTRACTOR = "ranges"
FACTS = {"range_row.from_m / to_m": "design chainage, m", "range_row.length_m": "stated length, m",
         "range_row.stated_total_m": "the table's Total row length, m", "range_row.group": "side + type cells",
         "range_row.round_m": "half a unit of the length's last printed digit, m",
         "range_row key": "key_struct = 'T<page>.<n>' (one table), key_chainage_m = From"}
NUM = re.compile(r"^\s*(\d[\d,]*(?:\.\d+)?)\s*$")
SIDE = re.compile(r"(?i)\b(lhs|rhs|bhs|both|left|right)\b")


def _ch(cell_text):
    c = chainage.parse(cell_text) if cell_text else None
    return c.m if c else None


def _chain_col(t, j):
    cells = [r[j] for r in t.body if j < len(r) and r[j]]
    return bool(cells) and sum(1 for x in cells if _ch(x) is not None) >= 0.5 * len(cells)


def columns(t):
    """(from, to, length, length unit or None) column indexes, or None when the table has no From/To pair."""
    words = [set(re.findall(r"[a-z]+", h.lower())) for h in t.header]
    fj = next((j for j in range(len(t.header)) if "from" in words[j] and _chain_col(t, j)), None)
    if fj is None:
        return None
    tj = next((j for j in range(fj + 1, len(t.header)) if _chain_col(t, j)), None)
    if tj is None:
        return None
    lj = next((j for j in range(tj + 1, len(t.header)) if "length" in words[j]), None)
    unit = None
    if lj is not None:
        unit = "km" if "km" in words[lj] else "m" if re.search(r"\(\s*m\s*\)|\bm\b|metre|meter", t.header[lj].lower()) else None
    return fj, tj, lj, unit


def _len(text):
    m = NUM.match(text or "")
    return float(m.group(1).replace(",", "")) if m else None


def _half_digit(text):
    """Half a unit of the last printed digit ('0.45' -> 0.005)."""
    m = NUM.match(text or "")
    dec = len(m.group(1).split(".")[1]) if m and "." in m.group(1) else 0
    return 0.5 * 10 ** -dec


def _infer_unit(rows, header_unit=None):
    """'km' or 'm': the unit under which more rows have Length == To - From (or twice it: both sides); the header's
    unit only breaks a tie (headers are often wrong or merged)."""
    def hits(k):
        return sum(1 for a, b, v in rows if v is not None and any(abs(v * k - f * (b - a)) <= f for f in (1, 2)))
    km, m = hits(1000), hits(1)
    return "km" if km > m else "m" if m > km else (header_unit or "m")


def _group(t, row, skip):
    side = next((m.group(1).upper() for x in row if x for m in [SIDE.search(x)] if m), "")
    kinds = [x for j, x in enumerate(row) if j not in skip and x and not re.search(r"\d", x)
             and "remark" not in (t.header[j].lower() if j < len(t.header) else "")]
    return " / ".join([side] + kinds[:1]).strip(" /")


def table_rows(t):
    """[(body index, from_m, to_m, length_m | None, rounding m, group, is_total)] of a range table, else []."""
    cols = columns(t)
    if cols is None:
        return []
    fj, tj, lj, unit = cols
    raw = []
    for i, row in enumerate(t.body):
        text = " ".join(x for x in row if x)
        total = bool(S.TOTAL.search(text))
        a, b = _ch(S.cell(row, fj)), _ch(S.cell(row, tj))
        v = _len(S.cell(row, lj)) if lj is not None else None
        h = _half_digit(S.cell(row, lj)) if lj is not None else 0
        if total and v is not None:
            raw.append((i, None, None, v, h, "", True))
        elif a is not None and b is not None:
            raw.append((i, a, b, v, h, _group(t, row, {fj, tj, lj}), False))
    unit = _infer_unit([(a, b, v) for _, a, b, v, _, _, tot in raw if not tot], unit)
    k = 1000 if unit == "km" else 1
    return [(i, a, b, None if v is None else round(v * k, 3), round(h * k, 3), g, tot) for i, a, b, v, h, g, tot in raw]


def extract(c, doc, path, pages=None):
    st = {"tables": 0, "range_tables": 0, "range_rows": 0, "total_rows": 0, "not_read": 0}
    try:
        tabs, _ = S.load(path, pages)
    except Exception:
        st["not_read"] = 1
        return st
    st["tables"] = len(tabs)
    seen = {}
    for t in tabs:
        rows = table_rows(t)
        if not rows:
            continue
        st["range_tables"] += 1
        page = t.row_page(0)[0]
        seen[page] = seen.get(page, 0) + 1
        struct = f"T{page}.{seen[page]}"
        for i, a, b, v, h, g, tot in rows:
            if tot:
                S.emit(c, doc, t, i, "range_row", {"stated_total_m": v, "round_m": h}, extractor=EXTRACTOR,
                       struct=struct)
                st["total_rows"] += 1
            else:
                S.emit(c, doc, t, i, "range_row", {"from_m": a, "to_m": b, "length_m": v, "round_m": h, "group": g},
                       extractor=EXTRACTOR, struct=struct, chainage_m=a)
                st["range_rows"] += 1
    c.commit()
    return st


if __name__ == "__main__":
    sys.exit(S.cli(sys.modules[__name__], "SCHEDULE_B"))
