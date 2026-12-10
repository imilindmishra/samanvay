"""Cost estimate reader (T-13): bill items, totals, recap lines, structure rows, package figures, formula graph.

The workbook is opened twice in read_only mode (formulas, cached values) and walked sheet by sheet, hidden
sheets included. Values always come from the cached view; the formula view tells which cells are formulas.

- Bill tables: a header row with an Amount column plus a Quantity or Rate column. Rows below it with a
  description and at least one number are `boq_item`s; rows labelled Total / Sub-total / Say are `boq_total`s
  (value = last number in the row).
- Formula graph: `refs(formula, sheet)` gives the A1 references of a formula (cross-sheet aware); `xl_cell.override`
  marks a numeric constant in a column run where >= 80 % of the siblings are formulas. When the siblings are plain
  links (=+'Mes'!I68), the cell they imply for the constant's row is resolved (`implied_source`) and its cached value
  stored as `xl_cell.override_source` (C06 compares it with the typed value).
- Cached errors (#REF!, #DIV/0!, #VALUE!, #N/A, ...) of formula cells become `xl_cell.cached_error`.
- Recap sheets (title or top rows say "recap"): every labelled row with an amount is an `abstract_line`.
- Structure sheets (visible only; hidden ones are working copies): every header row with a chainage and a
  structure-type column starts a block of `structure` facts keyed `TYPE@chainage_m` (for C03/C04): type, spans,
  width, skew. Width only from the one column whose header names the structure's overall width (overall, o/o,
  out to out, deck, total, or a bare "width"); carriageway / median / footpath / existing / other part widths are
  never taken, and two candidates abstain. Overall length is not read: estimate sheets head many unrelated columns
  "length" (piles, walls, barrels), and the loop's verifier found no strict reading (goal 1c, BLOCKED).
- Package figures from visible sheets: Total Project Cost, Total Civil Cost, GST %, project length -> `param`.
"""
import argparse, re, sys
from openpyxl.utils import get_column_letter

from samanvay import chainage, db

ROLES = {"COST_ESTIMATE"}
EXTRACTOR = "estimate"

FACTS = {
    "boq_item.item_code": "Sr./item number as printed (text); key_struct = 'Sheet!R<row>' for every boq_item fact",
    "boq_item.description": "item description (text, first 300 characters; text = the whole description when longer)",
    "boq_item.unit": "unit of quantity (text, as printed)",
    "boq_item.qty": "quantity (cached value), unit = printed unit",
    "boq_item.rate": "rate (cached value), INR per unit",
    "boq_item.amount": "amount (cached value), INR",
    "boq_item.amount_formula": "formula of the amount cell (text); absent when the amount is a constant",
    "boq_item.qty_formula": "formula of the quantity cell (text), when it is one",
    "boq_item.override": "1 when the amount cell is a hard-coded constant among formula siblings (see xl_cell.override)",
    "boq_total.amount": "Total / Sub-total / Say row value, INR; text = formula (e.g. =SUM(G5:G14)); key_struct 'Sheet!R<row>'",
    "boq_total.label": "the row label (text)",
    "abstract_line.amount": "recap-sheet line amount, INR; text = row label; key_struct 'Sheet!R<row>'",
    "abstract_line.formula": "formula of that amount cell (text)",
    "abstract_line.source_ref": "'Sheet!A1' when the amount is a single cross-sheet reference (roll-up link)",
    "xl_cell.override": "numeric constant (value) in a column run where >= 80 % of >= 3 siblings are formulas; key_struct 'Sheet!A1'",
    "xl_cell.override_sibling": "a formula sibling of that override (value = its A1 cell, text = its formula), same key_struct",
    "xl_cell.override_source": "cached value of the cell the sibling links imply for that override's row; text = 'Sheet!A1'; same key_struct",
    "xl_cell.cached_error": "cached error of a formula cell (#REF!, #DIV/0!, ...); text = formula",
    "structure.type": "normalised type MJB/MNB/ROB/RUB/FLYOVER/VUP/LVUP/SVUP/PUP/BOX/PIPE/SLAB/CULVERT; key_struct TYPE@chainage_m",
    "structure.raw_type": "type text as printed",
    "structure.nspans": "number of spans / cells",
    "structure.span_m": "span (first span when several groups), m",
    "structure.span_arrangement": "span text, e.g. '2x10' or '4x35 + 8x30'",
    "structure.width_m": "overall / deck width, m (the one column headed overall, o/o, deck, total or bare width)",
    "structure.skew_deg": "skew angle, degrees ('-' / nil -> 0; blank -> no fact)",
    "structure.amount": "structure amount, INR",
    "param.tpc_cr": "Total Project Cost, INR crore (cached value / 1e7)",
    "param.civil_cost_cr": "Total Civil Cost, INR crore",
    "param.gst_pct": "GST rate from a 'GST @ n%' label, %",
    "param.project_length_km": "project length from a 'Length of Project' row, km",
}

QTY = re.compile(r"(?i)^\s*(qty|quantity)\b")
RATE = re.compile(r"(?i)^\s*rate\b")
AMT = re.compile(r"(?i)^\s*(total\s+)?amount\b")
UNIT = re.compile(r"(?i)^\s*unit\b")
DESC = re.compile(r"(?i)descr|^\s*(name\s+of\s+)?items?\s*$|particular|^\s*structure\s*$|type\s+of\s+structure")
CODE = re.compile(r"(?i)^\s*(s|sr|sl|item)\.?\s*no\b")
TOTAL = re.compile(r"(?i)^\s*(grand\s+|sub[\s-]*)?total\b|^\s*say\b")
CHAIN = re.compile(r"(?i)chainage")
STYPE = re.compile(r"(?i)type\s+of\s+structure|^\s*structure\s*(type)?\s*$|proposed\s+type")
WIDTH = re.compile(r"(?i)width")
WIDTH_NOT = re.compile(r"(?i)carriage|median|foot|path|kerb|shoulder|lane|service|exist|road|crash|railing|parapet|"
                       r"wing|return|wall|pier|pile|abut|opening|vent|clear|rate|per\b|cost|amount")
WIDTH_OVERALL = re.compile(r"(?i)overall|o\s*/\s*o|out\s*to\s*out|deck|total|^\W*width\W*(\(\s*m\.?\s*\))?\W*$")
SPANTXT = re.compile(r"(?i)span|size|arrangement")
RECAP = re.compile(r"(?i)reca?p")
SKEW = re.compile(r"(?i)\s*(skew(\s+angle)?|angle\s+of\s+skew)\s*(\(\s*(deg(ree)?s?|°)\s*\))?\s*")  # fullmatch
SKEW_WORD = re.compile(r"(?i)skew")
SKEW_VAL = re.compile(r"(?i)(\d+(?:\.\d+)?)\s*(°|deg(ree)?s?)?")
REF = re.compile(r"(?<![\w.$])(?:(?:'((?:[^']|'')+)'|([A-Za-z_][\w.]*))!)?\$?([A-Z]{1,3})\$?(\d{1,7})"
                 r"(?::\$?([A-Z]{1,3})\$?(\d{1,7}))?(?![\w(])")
SPANS = re.compile(r"(\d+)\s*[x×@]\s*(\d+(?:\.\d+)?)")
TYPES = [(r"major\s*bridge|\bmjb\b", "MJB"), (r"minor\s*bridge|\bmnb\b", "MNB"), (r"\brob\b|road\s*over\s*bridge", "ROB"),
         (r"\brub\b", "RUB"), (r"flyover", "FLYOVER"), (r"light\s*vehicular|\blvup\b", "LVUP"),
         (r"small\s*vehicular|\bsvup\b", "SVUP"), (r"vehicular\s*under\s*pass|\bvup\b", "VUP"),
         (r"pedestrian|cattle|\bpup\b|\bcup\b", "PUP"), (r"\bbox\b", "BOX"), (r"pipe|\bhpc\b", "PIPE"),
         (r"slab", "SLAB"), (r"culvert", "CULVERT")]
EMPTY_ROW_STOP = 2000  # ponytail: stop a sheet after this many blank rows (sheets with 1M-row dimensions)


def formula_text(f):
    """Formula string of a formula-view cell value (plain or array formula), else None."""
    if isinstance(f, str) and f.startswith("="):
        return f
    t = getattr(f, "text", None)
    return t if isinstance(t, str) else None


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def cell_name(r, j):
    return f"{get_column_letter(j + 1)}{r}"


def refs(formula, sheet=None):
    """A1 references of a formula: list of (sheet, 'A1' or 'A1:B9'). String literals are ignored."""
    out = []
    for m in REF.finditer(re.sub(r'"[^"]*"', '""', formula or "")):
        sh = (m.group(1) or "").replace("''", "'") or m.group(2) or sheet
        a = f"{m.group(3)}{m.group(4)}"
        out.append((sh, f"{a}:{m.group(5)}{m.group(6)}" if m.group(5) else a))
    return out


def read_sheets(path, data_only_too=True):
    """Yield (title, state, rows_formula, rows_value) per worksheet, both read_only; rows are tuples."""
    import openpyxl
    wf = openpyxl.load_workbook(path, read_only=True, data_only=False)
    wv = openpyxl.load_workbook(path, read_only=True, data_only=True) if data_only_too else None
    try:
        for i, sf in enumerate(wf.worksheets):
            sv = wv.worksheets[i] if wv else None
            rf, rv, blank = [], [], 0
            it_v = sv.iter_rows(values_only=True) if sv else None
            for a in sf.iter_rows(values_only=True):
                b = next(it_v, ()) if it_v else ()
                rf.append(a); rv.append(b)
                blank = blank + 1 if all(x is None for x in a) else 0
                if blank >= EMPTY_ROW_STOP:
                    break
            while rf and all(x is None for x in rf[-1]):
                rf.pop(); rv.pop()
            yield sf.title, sf.sheet_state, rf, rv
    finally:
        wf.close()
        if wv:
            wv.close()


def _at(rows, r, j):
    row = rows[r] if r < len(rows) else ()
    return row[j] if j < len(row) else None


def _find(row, rx, last=False, exclude=None):
    hits = [j for j, v in enumerate(row) if isinstance(v, str) and rx.search(v) and not (exclude and exclude.search(v))]
    return (hits[-1] if last else hits[0]) if hits else None


LUMP = re.compile(r"\blump\b|^\s*l\.?\s*s\.?\s*$|^\s*l/s\s*$", re.I)


def _exempt(rf, r, j, first_formula_row):
    """A constant that is meant to be typed: the input at the head of a chain (it precedes every formula of its run
    and a formula below only copies it: =D7 / =+D7), or a row marked lump sum (label or unit)."""
    me = re.compile(rf"^=\+?\$?{get_column_letter(j + 1)}\$?{r + 1}$", re.I)
    if r < first_formula_row and any(me.match((formula_text(_at(rf, r2, j)) or "").replace(" ", ""))
                                     for r2 in range(r + 1, len(rf))):
        return True
    return any(isinstance(v, str) and LUMP.search(v) for v in (rf[r] if r < len(rf) else ()))


def overrides(rf):
    """{(r, j): (r2, j2) sibling formula} for numeric constants in formula-dominated column runs
    (chain inputs and lump-sum rows excepted)."""
    out = {}
    width = max((len(r) for r in rf), default=0)
    for j in range(width):
        run_f, run_c = [], []

        def flush():
            if len(run_f) >= 3 and len(run_f) / (len(run_f) + len(run_c)) >= 0.8:
                for rc in run_c:
                    if not _exempt(rf, *rc, run_f[0][0]):
                        out[rc] = min(run_f, key=lambda rf_: abs(rf_[0] - rc[0]))
        for r in range(len(rf)):
            v = _at(rf, r, j)
            if v is None:
                continue
            if formula_text(v):
                run_f.append((r, j))
            elif is_num(v):
                run_c.append((r, j))
            else:  # a text cell ends the run
                flush(); run_f, run_c = [], []
        flush()
    return out


LINK1 = re.compile(r"^=\+?\s*(?:(?:'(?:[^']|'')+'|[\w.]+)!)?\$?[A-Z]{1,3}\$?\d+\s*$")


def _link(f, title):
    """(sheet, column letters, row) of a plain single-cell link formula (=+'Mes'!I68, =C5), else None."""
    ft = formula_text(f)
    if not (ft and LINK1.match(ft)):
        return None
    sh, a1 = refs(ft, title)[0]
    m = re.fullmatch(r"([A-Z]+)(\d+)", a1)
    return (sh, m.group(1), int(m.group(2)))


def implied_source(title, rf, r, j):
    """The cell the formula siblings of constant (r, j) imply for its row (0-based r, j), or None when unsure:
    ('cell', sheet, col, row) or ('nth', sheet, col, row_a, row_b, k, n) = k-th of the n cells between the two
    neighbours' targets that look like them (same label left of the column); rows 1-based.
    Tried in order: (1) another link of this row and of a neighbour's row point to the same column of the same sheet:
    shift by the neighbour's offset between its two links; (2) both neighbours link with the same row offset (copied
    down): the same offset from this row; (3) the constants between the two neighbours map in order onto the look-alike
    target rows between the neighbours' targets (needs the same count)."""
    def near(step):
        rr = r + step
        while 0 <= rr < len(rf):
            v = _at(rf, rr, j)
            if formula_text(v):
                return rr
            if v is not None and not is_num(v):
                return None  # a text cell ends the run
            rr += step
        return None
    up, dn = near(-1), near(1)
    sib = {s: _link(_at(rf, s, j), title) for s in (up, dn) if s is not None}
    sib = {s: l for s, l in sib.items() if l}
    got = set()
    for jy in range(len(rf[r])):
        ly = _link(_at(rf, r, jy), title) if jy != j else None
        for s, ls in (sib.items() if ly else ()):
            sy = _link(_at(rf, s, jy), title)
            if sy and sy[0] == ly[0] == ls[0] and sy[1] == ly[1]:
                got.add(("cell", ls[0], ls[1], ly[2] + ls[2] - sy[2]))
    if got:
        return got.pop() if len(got) == 1 else None
    la, lb = sib.get(up), sib.get(dn)
    if not (la and lb and la[:2] == lb[:2]):
        return None
    if la[2] - up == lb[2] - dn:
        return ("cell", la[0], la[1], r + la[2] - up)
    if la[2] < lb[2]:
        consts = [x for x in range(up + 1, dn) if is_num(_at(rf, x, j))]
        return ("nth", la[0], la[1], la[2], lb[2], consts.index(r), len(consts))
    return None


def _label_left(row, jc):
    """Normalised nearest text left of column jc (0-based): what a target row looks like ('total', 'say', ...)."""
    for v in reversed(row[:jc]):
        if isinstance(v, str) and v.strip() and not v.startswith("#"):
            return re.sub(r"[\W_]+", " ", v.lower()).strip()
    return None


def resolve_sources(path, pending):
    """[(item, sheet, 'A1', value)] for pending [(item, plan)] (plans from implied_source); the target sheets are read
    once more from the cached-value view. Unresolvable plans (missing sheet, non-numeric target, count mismatch) drop."""
    import openpyxl
    from openpyxl.utils import column_index_from_string
    want = {}
    for _, p in pending:
        want[p[1]] = max(want.get(p[1], 0), max(p[3:5]) if p[0] == "nth" else p[3])
    vals, out = {}, []
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            if ws.title in want:
                vals[ws.title] = list(ws.iter_rows(max_row=want[ws.title], values_only=True))
    finally:
        wb.close()
    for item, p in pending:
        rows = vals.get(p[1])
        if rows is None or len(rows) < (p[4] if p[0] == "nth" else p[3]) or (p[0] == "cell" and p[3] < 1):
            continue
        jc = column_index_from_string(p[2]) - 1
        if p[0] == "cell":
            row = p[3]
        else:
            _, _, _, ra, rb, k, n = p
            sig = _label_left(rows[ra - 1], jc)
            hits = [x for x in range(ra + 1, rb) if is_num(_at(rows, x - 1, jc)) and _label_left(rows[x - 1], jc) == sig]
            if not sig or sig != _label_left(rows[rb - 1], jc) or len(hits) != n:
                continue
            row = hits[k]
        v = _at(rows, row - 1, jc)
        if is_num(v):
            out.append((item, p[1], f"{p[2]}{row}", v))
    return out


def stype(text):
    t = str(text or "")
    for rx, code in TYPES:
        if re.search(rx, t, re.I):
            return code
    return None


def chainage_m(v):
    if is_num(v):
        return int(round(v * 1000 if v < 1000 else v))
    ch = chainage.parse(str(v or ""), header_says_chainage=True)
    return ch.m if ch else None


def extract(c, doc, path):
    stats = {"sheets": 0, "hidden": 0, "formulas": 0, "array_formulas": 0, "cached_errors": 0, "uncached": 0,
             "graph_edges": 0, "cross_sheet_edges": 0, "item_rows": 0, "items": 0, "items_with_qty_rate_amount": 0, "totals": 0,
             "abstract_lines": 0, "overrides": 0, "structures": 0, "params": 0, "not_read": 0}
    role = doc["role"] or "COST_ESTIMATE"

    def F(entity, attr, value, sheet, cell, **kw):
        db.add_fact(c, doc["id"], entity, attr, value, sheet=sheet, cell=cell, extractor=EXTRACTOR,
                    source_role=role, **kw)
    pending = []  # (('Sheet!A1', sheet, A1), plan) of overrides whose implied source must be read
    try:
        for title, state, rf, rv in read_sheets(path):
            stats["sheets"] += 1
            stats["hidden"] += state != "visible"
            _sheet(F, title, state, rf, rv, stats, pending)
    except Exception:
        stats["not_read"] += 1
    try:  # an unresolved source only keeps the plain override finding
        for (key, sheet, a1), sh, src, v in resolve_sources(path, pending) if pending else ():
            F("xl_cell", "override_source", v, sheet, a1, struct=key, text=f"{sh}!{src}")
    except Exception:
        pass
    c.commit()
    stats["items_with_qty_rate_amount_pct"] = round(100.0 * stats["items_with_qty_rate_amount"] / stats["items"], 2) \
        if stats["items"] else 0.0
    return stats


def _sheet(F, title, state, rf, rv, stats, pending=None):
    # cell scan: formula counts, cached errors, graph edges
    for r, row in enumerate(rf):
        for j, f in enumerate(row):
            ft = formula_text(f)
            if not ft:
                continue
            plain = isinstance(f, str)
            stats["formulas" if plain else "array_formulas"] += 1
            v = _at(rv, r, j)
            if v is None:
                stats["uncached"] += 1
            elif isinstance(v, str) and v.startswith("#") and plain:
                stats["cached_errors"] += 1
                F("xl_cell", "cached_error", v, title, cell_name(r + 1, j), text=ft[:200], struct=f"{title}!{cell_name(r + 1, j)}")
            for sh, _ in refs(ft, title):
                stats["graph_edges"] += 1
                stats["cross_sheet_edges"] += sh != title
    _bill(F, title, rf, rv, stats, pending)
    if state == "visible":
        _structures(F, title, rf, rv, stats)
        _params(F, title, rv, stats)


def _first(*idx):
    return next((j for j in idx if j is not None), None)


def _header(rows, test, limit=60):
    for r, row in enumerate(rows[:limit]):
        if test(row):
            return r
    return None


def _bill(F, title, rf, rv, stats, pending=None):
    h = _header(rv, lambda row: _find(row, AMT) is not None and (_find(row, QTY) is not None or _find(row, RATE) is not None))
    top = " ".join(str(v) for row in rv[:5] for v in row if isinstance(v, str))
    recap = bool(RECAP.search(title) or RECAP.search(top))
    if h is None:
        h = _header(rv, lambda row: _find(row, AMT) is not None) if recap else None
        if h is None:
            return
    hdr = rv[h]
    jq, jr, ja, ju = _find(hdr, QTY), _find(hdr, RATE), _find(hdr, AMT), _find(hdr, UNIT)
    jd, jc = _find(hdr, DESC), _find(hdr, CODE)
    ovr = overrides(rf)

    def flag(r):
        """xl_cell.override (+ sibling) for this row's qty/amount cells; True when the amount cell is one."""
        for j in {jq, ja} - {None}:
            if (r, j) in ovr:
                (r2, j2), key = ovr[(r, j)], f"{title}!{cell_name(r + 1, j)}"
                F("xl_cell", "override", _at(rv, r, j), title, cell_name(r + 1, j), struct=key,
                  text=f"constant among formula siblings in column {get_column_letter(j + 1)}")
                F("xl_cell", "override_sibling", cell_name(r2 + 1, j2), title, cell_name(r2 + 1, j2), struct=key,
                  text=(formula_text(_at(rf, r2, j2)) or "")[:200])
                stats["overrides"] += 1
                plan = implied_source(title, rf, r, j) if pending is not None else None
                if plan:
                    pending.append(((key, title, cell_name(r + 1, j)), plan))
        return (r, ja) in ovr
    for r in range(h + 1, len(rv)):
        row = rv[r]
        if not any(v is not None for v in row):
            continue
        key = f"{title}!R{r + 1}"
        lab = next((v for v in row if isinstance(v, str) and TOTAL.search(v)), None)
        if lab:
            nums = [j for j, v in enumerate(row) if is_num(v)]
            if nums:
                j = nums[-1]
                F("boq_total", "amount", row[j], title, cell_name(r + 1, j), struct=key, unit="INR",
                  text=(formula_text(_at(rf, r, j)) or "")[:200])
                F("boq_total", "label", lab.strip()[:120], title, cell_name(r + 1, row.index(lab)), struct=key)
                stats["totals"] += 1
                flag(r)
            continue
        desc = _at(rv, r, jd) if jd is not None else None
        if not (isinstance(desc, str) and len(desc.strip()) >= 2):
            continue
        q, rt, a = (_at(rv, r, j) if j is not None else None for j in (jq, jr, ja))
        if recap and jq is None and jr is None:
            if is_num(a):
                ft = formula_text(_at(rf, r, ja)) or ""
                F("abstract_line", "amount", a, title, cell_name(r + 1, ja), struct=key, unit="INR", text=desc.strip()[:120])
                if ft:
                    F("abstract_line", "formula", ft[:200], title, cell_name(r + 1, ja), struct=key)
                    rr = refs(ft, title)
                    if len(rr) == 1 and rr[0][0] != title and re.fullmatch(r"=\+?\s*('[^']+'|[\w.]+)!\$?[A-Z]+\$?\d+\s*", ft):
                        F("abstract_line", "source_ref", f"{rr[0][0]}!{rr[0][1]}", title, cell_name(r + 1, ja), struct=key)
                stats["abstract_lines"] += 1
                flag(r)
            continue
        if not any(is_num(v) for v in (q, rt, a)):
            continue
        stats["item_rows"] += 1
        if any(is_num(v) and v != 0 for v in (q, a)):  # billable: non-zero quantity or amount
            stats["items"] += 1
            stats["items_with_qty_rate_amount"] += all(is_num(v) for v in (q, rt, a))
        full = desc.strip()
        F("boq_item", "description", full[:300], title, cell_name(r + 1, jd), struct=key,
          text=full[:2000] if len(full) > 300 else None)
        if jc is not None and _at(rv, r, jc) is not None:
            F("boq_item", "item_code", str(_at(rv, r, jc)).strip()[:40], title, cell_name(r + 1, jc), struct=key)
        if ju is not None and _at(rv, r, ju) is not None:
            F("boq_item", "unit", str(_at(rv, r, ju)).strip()[:20], title, cell_name(r + 1, ju), struct=key)
        for attr, j, v in (("qty", jq, q), ("rate", jr, rt), ("amount", ja, a)):
            if j is not None and is_num(v):
                F("boq_item", attr, v, title, cell_name(r + 1, j), struct=key, unit="INR" if attr != "qty" else None)
        for attr, j in (("amount_formula", ja), ("qty_formula", jq)):
            ft = formula_text(_at(rf, r, j)) if j is not None else None
            if ft:
                F("boq_item", attr, ft[:200], title, cell_name(r + 1, j), struct=key)
        if flag(r):
            F("boq_item", "override", 1, title, cell_name(r + 1, ja), struct=key)


NOT_OLD = re.compile(r"(?i)existing|reverse|old")


def _structures(F, title, rf, rv, stats):
    """Every structure header row starts a block that runs to the next one (minor / major bridge tables etc.)."""
    heads = [r for r, row in enumerate(rv)
             if _find(row, CHAIN, exclude=NOT_OLD) is not None and _find(row, STYPE) is not None]
    for i, h in enumerate(heads):
        _block(F, title, rf, rv, h, heads[i + 1] if i + 1 < len(heads) else len(rv), stats)


def _skew(v):
    """A plain angle 0-90 deg ('-', nil, square, no skew = 0); anything else (ratios, several numbers) abstains."""
    if is_num(v):
        return float(v) if 0 <= v <= 90 else None
    t = str(v or "").strip()
    if re.fullmatch(r"(?i)[-–]|nil|square|no\s+skew", t):
        return 0.0
    m = SKEW_VAL.fullmatch(t)
    return float(m.group(1)) if m and float(m.group(1)) <= 90 else None


def _width_col(hdr):
    """The one overall-width column of a header row; part widths never count; several candidates -> None."""
    c = [j for j, v in enumerate(hdr) if isinstance(v, str) and WIDTH.search(v) and not WIDTH_NOT.search(v)]
    o = [j for j in c if WIDTH_OVERALL.search(hdr[j])]
    return o[0] if len(o) == 1 else None


def _block(F, title, rf, rv, h, end, stats):
    hdr = rv[h]
    jch = _first(_find(hdr, re.compile(r"(?i)design\s+chainage")), _find(hdr, CHAIN, exclude=NOT_OLD))
    jts = [j for j in (_find(hdr, re.compile(r"(?i)proposed.*type|type.*proposed")), _find(hdr, STYPE)) if j is not None]
    jw, ja = _width_col(hdr), _find(hdr, AMT)
    js = _find(hdr, SPANTXT, last=True, exclude=SKEW_WORD)
    sks = [j for j, v in enumerate(hdr) if isinstance(v, str) and SKEW.fullmatch(v)]
    jsk = sks[0] if len(sks) == 1 else None
    rows = []
    for r in range(h + 1, end):
        jt = next((j for j in jts if stype(_at(rv, r, j))), jts[0])  # proposed type, else the type column
        code, m = stype(_at(rv, r, jt)), chainage_m(_at(rv, r, jch))
        if code and m:
            rows.append((r, jt, code, m))
    for r, jt, code, m in rows:
        row, raw = rv[r], _at(rv, r, jt)
        key = f"{code}@{m}"
        cn = lambda j: cell_name(r + 1, j)
        F("structure", "type", code, title, cn(jt), struct=key, chainage_m=m, text=str(raw)[:80])
        F("structure", "raw_type", str(raw).strip()[:80], title, cn(jt), struct=key, chainage_m=m)
        xs = [j for j, v in enumerate(row) if isinstance(v, str) and v.strip().lower() in ("x", "×")]
        nsp = sp = total = None
        if xs and is_num(_at(rv, r, xs[-1] - 1)) and is_num(_at(rv, r, xs[-1] + 1)):
            nsp, sp, jsp = _at(rv, r, xs[-1] - 1), _at(rv, r, xs[-1] + 1), xs[-1] + 1
            txt, total = f"{nsp:g}x{sp:g}", nsp * sp
        elif js is not None and isinstance(_at(rv, r, js), str) and SPANS.search(_at(rv, r, js)):
            txt, jsp = _at(rv, r, js).strip(), js
            groups = SPANS.findall(txt)
            nsp, sp = sum(int(n) for n, _ in groups), float(groups[0][1])
            total = sum(int(n) * float(s) for n, s in groups)
        if sp is not None:
            F("structure", "nspans", nsp, title, cn(jsp), struct=key, chainage_m=m)
            F("structure", "span_m", sp, title, cn(jsp), struct=key, chainage_m=m, unit="m")
            F("structure", "span_arrangement", txt, title, cn(jsp), struct=key, chainage_m=m)
        for attr, j, unit in (("width_m", jw, "m"), ("amount", ja, "INR")):
            if j is not None and is_num(_at(rv, r, j)):
                F("structure", attr, _at(rv, r, j), title, cn(j), struct=key, chainage_m=m, unit=unit)
        sk = _skew(_at(rv, r, jsk)) if jsk is not None else None
        if sk is not None:
            F("structure", "skew_deg", sk, title, cn(jsk), struct=key, chainage_m=m, unit="deg")
        stats["structures"] += 1


PARAMS = [("tpc_cr", re.compile(r"(?i)^\s*total\s+project\s+cost"), 1e-7, "INR Cr"),
          ("civil_cost_cr", re.compile(r"(?i)^\s*total\s+civil\s+cost\s*:?\s*$"), 1e-7, "INR Cr"),
          ("project_length_km", re.compile(r"(?i)length\s+of\s+(the\s+)?project"), 1, "km")]
GST = re.compile(r"(?i)\bgst\s*@\s*(\d+(?:\.\d+)?)\s*%")


def _params(F, title, rv, stats):
    for r, row in enumerate(rv):
        for j, v in enumerate(row):
            if not isinstance(v, str) or len(v.strip()) < 4:
                continue
            m = GST.search(v)
            if m:
                F("param", "gst_pct", float(m.group(1)), title, cell_name(r + 1, j), unit="%", text=v.strip()[:120])
                stats["params"] += 1
            for attr, rx, k, unit in PARAMS:
                if rx.search(v):
                    jn = next((jj for jj in range(j + 1, len(row)) if is_num(row[jj])), None)
                    if jn is not None:
                        F("param", attr, round(row[jn] * k, 6), title, cell_name(r + 1, jn), unit=unit,
                          text=f"{v.strip()[:100]}: {row[jn]}")
                        stats["params"] += 1
            break  # only the first label-like text cell of a row is its label


def main(argv=None):
    from samanvay.agg import fmt
    ap = argparse.ArgumentParser(prog="samanvay.extract.estimate")
    ap.add_argument("--pdf", required=True, help="workbook path")
    ap.add_argument("--summary", action="store_true")
    ns = ap.parse_args(argv)
    c = db.connect()
    did = db.insert_document(c, sha256="-", rel_path="input", role="COST_ESTIMATE")
    st = extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), ns.pdf)
    for k, v in st.items():
        print(f"{k}={fmt(v)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
