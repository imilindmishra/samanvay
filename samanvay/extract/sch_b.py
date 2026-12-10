"""Schedule B extractor (T-09 structures, T-10 everything else).

Each table is classified by the text printed between it and the previous table (across page breaks;
running page headers dropped): the last heading-like line with a keyword decides ("2.9.2 Vehicle
Underpasses (VUP)" -> VUP). A table with no text above it continues the previous table's section.
Tables are taken unstitched: the engine's stitcher joins e.g. a VUP table with the LVUP table that
starts the next page, since their headers are identical.

Column labels are the header text of each column (engine header rows + any header-looking rows
before the first data row); a value in an unlabelled column takes the nearest label (merged cells).
Every table row becomes one extract (page + row bbox) carrying several facts.

Rule-author notes
- structure key (fact.key_struct) = "<TYPE>@<chainage_m>", e.g. "MNB@12180"; a duplicate row gets the
  same key but its own extract_id, so group facts by extract_id, not by key.
- span_arrangement is normalised "3x30", "1x1.2" (pipe dia), "4x30+4x35+4x30"; span_total_m = sum.
  overall_length_m is only the length the table states (total length / total clear vent).
- width_m: first width column that is not a service-road (SR) column; "2 x 12.775" -> 25.55.
- type CULVERT = a culvert whose kind the table does not name (e.g. "reconstruction of existing culverts");
  match culverts across documents on type_family == "culvert". A dimensionless list (repair details)
  that re-mentions an already listed structure is skipped, so it does not look like a duplicate.
- disposition from the row remarks first, then the section heading: new | widen | reconstruct |
  retain | rehab; absent when neither says (e.g. LVUP rows without remarks).
- range rows (service/slip/connecting roads, separators, drains, realignments, bypasses, TCS rows):
  from_m/to_m are taken in the order printed (a reversed row stays reversed, for C23).
- stated totals: entity = the table kind, attribute stated_total_m (the table's "Total" row);
  structure counts from the summary table: entity structure_count, key_struct = TYPE, attribute stated_count.
- any other Schedule B table (walls, barriers, footpaths, work zones ...) whose rows mostly give a From and a To
  chainage is read generically: entity range_row, key_struct = table id 'T<page>.<n>' (first page of a table continued
  over pages), lengths converted to m by the unit under which rows agree with To - From (as extract/ranges.py).
- Total rows of range tables keep each value with its own column: stated_total_m (the length / total column; a
  single-value Total row of a table with only LHS/RHS columns = both sides), stated_total_lhs_m / _rhs_m,
  stated_total_count; total_level = sub | grand ('Sub Total', 'each side'; a plain Total is a sub-total when the
  table also has a Grand Total). Carried / brought forward rows are skipped. `table_id` = table id on every range fact.
"""
import re, sys
from collections import Counter

import pymupdf

from samanvay import chainage, db, tables
from samanvay.extract import ranges, tcs_dwg
from samanvay.extract.schedtab import emit, num, running_lines

ROLES = {"SCHEDULE_B"}
EXTRACTOR = "sch_b"

FACTS = {
    "structure.type": "MJB MNB VUP LVUP SVUP PUP VOP ROB RUB FLYOVER IC FOB BOX PIPE SLAB CULVERT SYPHON",
    "structure.type_family": "bridge | culvert | underpass | grade_separator | rail | footbridge",
    "structure.chainage_m": "design chainage, m (int)",
    "structure.chainage_system": "'existing' when the row gives an existing chainage",
    "structure.span_arrangement": "normalised 'NxS' terms joined by '+', e.g. 3x30",
    "structure.n_spans": "number of spans (pipes for pipe culverts)",
    "structure.span_m": "largest span (pipe diameter), m",
    "structure.span_total_m": "sum of spans, m (computed)",
    "structure.overall_length_m": "stated total length / total clear vent, m",
    "structure.width_m": "total / main-carriageway width, m",
    "structure.vertical_clearance_m": "minimum vertical clearance, m",
    "structure.height_m": "culvert height, m",
    "structure.skew_deg": "skew angle, degrees ('-' -> 0)",
    "structure.disposition": "new | widen | reconstruct | retain | rehab",
    "structure.crossing": "crossing type / name (Balancing, Stream, Canal, ...)",
    "structure_count.stated_count": "summary table count per structure TYPE (key_struct)",
    "<range>.from_m / to_m": "range rows; <range> = service_road slip_road connecting_road separator drain "
                             "realignment bypass tcs_row",
    "<range>.length_m / length_lhs_m / length_rhs_m": "lengths stated in the row, m",
    "<range>.side": "LHS | RHS | BHS (both)",
    "<range>.width_m": "paved carriageway / separator / drain width, m (not a ROW / formation / land width)",
    "<range>.width_label": "header of the width column",
    "<range>.alt_from_m / alt_to_m": "the existing (old) From/To pair when the headers name an existing and a "
                                     "design (new / proposed) pair; from_m/to_m = the design pair",
    "<range>.tcs": "TCS id named in the row (TCS-10)",
    "<range>.remarks": "remarks text",
    "<range>.height_m / count": "height column (m) / count (Nos) column",
    "<range>.group": "the row's first plain-text cell (type of barrier, activity ...): rows of one kind",
    "<range>.table_id / round_m": "table id 'T<page>.<n>' / half a unit of the length's last printed digit, m",
    "range_row.*": "generic From/To table of Schedule B (walls, barriers, footpaths ...), same attributes",
    "<kind>.stated_total_lhs_m / stated_total_rhs_m / stated_total_count / total_level": "per-column totals",
    "<range>.ch_system": "'other_road' when the chainage cell names another highway (409+810 (NH-44))",
    "<kind>.stated_total_m": "a table's Total row (C05)",
    "tcs_type.description": "TCS legend: key_struct = TCS id",
    "tcs_type.lanes / service_road_width_m / slip_road_width_m": "parsed from the TCS description",
    "junction.chainage_m": "design chainage, m; also type, category, leads_left, leads_right, kind, median_opening",
    "facility.type": "bus_bay | truck_lay_bye | toll_plaza | rest_area (with chainage_m)",
    "project.start_m / end_m": "project limits, design chainage m",
    "project.length_m": "stated project length, m",
    "param.lanes": "proposed number of lanes",
    "row_width.width_m": "ROW stated in Sch B text, m",
    "row_width.reference": "SCHEDULE_A when Sch B refers ROW to Schedule A",
}

# section keyword -> kind; within the last keyword line the first match wins
KINDS = [
    (r"\bLVUP\b|light\s+vehic\w*\s+under\s*pass", "LVUP"),
    (r"\bSVUP\b|small\w*\s+vehic\w*\s+under\s*pass", "SVUP"),
    (r"\bVUP\b|vehic\w*\s+under\s*pass", "VUP"),
    (r"\bVOP\b|vehic\w*\s+over\s*pass", "VOP"),
    (r"\b[PC]UP\b|pedestrian\s+under\s*pass|cattle\s*/?\s*\w*\s*under\s*pass", "PUP"),
    (r"\bROB\b|road\s+over\s+(?:bridge|rail)", "ROB"),
    (r"\bRUB\b|road\s+under\s+(?:bridge|rail)", "RUB"),
    (r"flyover", "FLYOVER"),
    (r"interchange", "IC"),
    (r"\bFOB\b|foot\s*over\s*bridge|skywalk", "FOB"),
    (r"major\s+bridge", "MJB"),
    (r"minor\s+bridge", "MNB"),
    (r"canal\s+s\s*h?\s*[iy]\s*h?\s*p\s*h\s*o\s*n", "SYPHON"),
    (r"box\s+culvert", "BOX"),
    (r"pipe\s+culvert", "PIPE"),
    (r"slab\s+culvert", "SLAB"),
    (r"culvert", "CULVERT"),
    (r"summary", "summary"),
    (r"service\s+road", "service_road"),
    (r"slip\s+road", "slip_road"),
    (r"connecting\s+road", "connecting_road"),
    (r"separator", "separator"),
    (r"realign", "realignment"),
    (r"bypass", "bypass"),
    (r"typical\s+cross[\s-]*section", "tcs_row"),
    (r"junction|intersection", "junction"),
    (r"\bdrain", "drain"),
    (r"footpath|barrier|guard\s*rail|wall\b|retaining|toe\s+wall|pavement|overlay|work\s+zone|"
     r"traffic\s+management|open\s+well|nalla|clearance", "other"),
]
KINDS = [(re.compile(p, re.I), k) for p, k in KINDS]
FAMILY = {"MJB": "bridge", "MNB": "bridge", "SYPHON": "bridge", "VUP": "underpass", "LVUP": "underpass",
          "SVUP": "underpass", "PUP": "underpass", "VOP": "grade_separator", "FLYOVER": "grade_separator",
          "IC": "grade_separator", "ROB": "rail", "RUB": "rail", "FOB": "footbridge", "BOX": "culvert",
          "PIPE": "culvert", "SLAB": "culvert", "CULVERT": "culvert"}
RANGE_KINDS = {"service_road", "slip_road", "connecting_road", "separator", "drain", "realignment", "bypass",
               "tcs_row"}
SUMMARY_NAMES = [(rx, k) for rx, k in KINDS if k in FAMILY]
DISPOSITION = [(re.compile(p, re.I), k) for p, k in [
    (r"re-?\s*construct", "reconstruct"), (r"widen", "widen"), (r"retain", "retain"),
    (r"repair|rehab|strengthen", "rehab"), (r"\bnew\b|additional", "new")]]
FACILITY = [(re.compile(p, re.I), k) for p, k in [
    (r"bus\s*bay", "bus_bay"), (r"truck\s*lay[\s-]*b", "truck_lay_bye"),
    (r"toll\s*plaza", "toll_plaza"), (r"\brest\s*areas?\b|\bwayside\s+amenit", "rest_area")]]
SPAN = re.compile(r"(\d+)\s*(?:nos?\.?)?\s*[x×X@*]\s*(\d+(?:\.\d+)?)")
NUMBERED = re.compile(r"^(?:\(?\d+(?:\.\d+)*\)?\.?|\(?[a-z]\)|\(?[ivx]+\)|[A-Z]\.)\s+\S")
SLASH = re.compile(r"^\s*(\d+)\s*/\s*(\d+(?:\.\d+)?)")
SERIAL = re.compile(r"^\(?\d{1,3}[.)]?$")
PLUS_CH = r"(\d{1,3}\s*\+\s*\d{3}(?:\.\d+)?)"
LIMITS = re.compile(r"(?i)from\s+(?:design\s+)?(?:ch(?:ainage)?\.?\s*)?(?:km\.?\s*)?" + PLUS_CH +
                    r"\s*(?:km)?\s*to\s+(?:design\s+)?(?:ch(?:ainage)?\.?\s*)?(?:km\.?\s*)?" + PLUS_CH)
LENGTH = re.compile(r"(?i)length\s*(?:of\s*)?(?:about\s*)?(\d+(?:\.\d+)?)\s*km")
WORDNUM = {"two": 2, "four": 4, "six": 6, "eight": 8}
LANES = re.compile(r"(?i)\b(two|four|six|eight|[2468])[\s-]*lan(?:ing|ed)\b")
LANES_TO = re.compile(r"(?i)\bto\s+(two|four|six|eight|[2468])[\s-]*lane\b")
ROW_RE = re.compile(r"(?i)right\s+of\s+way|\bP?ROW\b")


# ---------------------------------------------------------------- small parsers
def parse_spans(text):
    """'3 x 30.0' / '4x30 + 4x35' / '1 x 1.2 dia' / '2 @ 25' -> [(n, span)]; a lone number -> [(1, n)]."""
    t = (text or "").replace(",", "")
    terms = [(int(n), float(s)) for n, s in SPAN.findall(t)]
    m = SLASH.match(t)
    if not terms and m:                       # '1/3.0/3.0' = nos / span / height
        terms = [(int(m.group(1)), float(m.group(2)))]
    if not terms:
        v = num(t)
        terms = [(1, v)] if v else []
    return [(n, s) for n, s in terms if n > 0 and s > 0]


def strict_num(s):
    """Number only when the whole cell is a number ('1,450' -> 1450.0; 'TCS-7A' -> None)."""
    t = (s or "").replace(",", "").strip()
    return float(t) if re.fullmatch(r"\d+(?:\.\d+)?", t) else None


def fmt_num(v):
    return f"{v:g}"


def arrangement(terms):
    return "+".join(f"{n}x{fmt_num(s)}" for n, s in terms)


def width(text):
    """'24.50' -> 24.5; '2 x 12.775' -> 25.55 (two carriageways)."""
    m = SPAN.search(text or "")
    return round(int(m.group(1)) * float(m.group(2)), 3) if m else num(text)


def skew(text):
    t = (text or "").strip()
    return 0.0 if t in ("-", "–", "0", "Nil", "nil") else num(t)


def first_kind(text, kinds=KINDS):
    for rx, k in kinds:
        m = rx.search(text)
        if m:
            return k, m.start()
    return None, None


def section_kind(lines):
    """Kind from the last line that has a keyword; first (left-most) match on that line wins."""
    for line in reversed(lines):
        hits = [(m.start(), k) for rx, k in KINDS for m in [rx.search(line)] if m]
        if hits:
            return min(hits)[1]
        if NUMBERED.match(line):          # a numbered heading without keyword closes the search
            return None
    return None


def disposition(*texts):
    for t in texts:
        for rx, k in DISPOSITION:
            if t and rx.search(t):
                return k
    return None


# ---------------------------------------------------------------- table loading
def is_data_row(cells):
    vals = [c for c in cells if c]
    if not vals or vals[0].lower().startswith("nil"):
        return False
    return bool(SERIAL.match(vals[0])) or any(re.search(r"\d\s*\+\s*\d{3}", v) for v in vals)


def is_total_row(cells):
    vals = [c for c in cells if c]
    return bool(vals) and bool(re.match(r"(?i)^(?:sub[\s-]*|grand\s+)?total\b", vals[0]))


def labels_of(t):
    """(labels per column, index of first data/total row in t.body). The engine's header test takes
    text-heavy data rows (junction lists) for header rows: cut the header at the first data row."""
    for h in range(t.header_rows):
        if is_data_row([tables.clean(c) for c in t.raw[h]]):
            t.header_rows = h
            break
    body = t.body
    k = next((i for i, r in enumerate(body) if is_data_row(r) or is_total_row(r)), len(body))
    hdr = [[tables.clean(c) for c in r] for r in t.raw[:t.header_rows]] + body[:k]
    labels = [" ".join(r[j] for r in hdr if j < len(r) and r[j]) for j in range(t.ncols)]
    return labels, k


def align_labels(labels, body):
    """Label for every data column. Merged header cells put a label a column or two off its values, so
    data columns are matched to labelled columns in order (monotone, least total index distance)."""
    data = sorted({j for r in body if is_data_row(r) for j, v in enumerate(r) if v})
    labs = [j for j, l in enumerate(labels) if l]
    n, m, skip = len(data), len(labs), 4
    INF = float("inf")
    f = [[INF] * (m + 1) for _ in range(n + 1)]
    f[0] = [0.0] * (m + 1)
    for i in range(1, n + 1):
        f[i][0] = f[i - 1][0] + skip
        for k in range(1, m + 1):
            f[i][k] = min(f[i][k - 1], f[i - 1][k] + skip, f[i - 1][k - 1] + abs(data[i - 1] - labs[k - 1]))
    out, i, k = [""] * len(labels), n, m
    while i > 0 and k > 0:
        if f[i][k] == f[i - 1][k - 1] + abs(data[i - 1] - labs[k - 1]):
            out[data[i - 1]] = labels[labs[k - 1]]; i -= 1; k -= 1
        elif f[i][k] == f[i][k - 1]:
            k -= 1
        else:
            i -= 1
    return out


def page_lines(doc, tabs):
    """[(page, y, bbox, text)] outside tables, running headers and bare page numbers dropped."""
    running = running_lines(doc)
    out = []
    for p in doc:
        boxes = [pymupdf.Rect(t.bbox) for t in tabs if t.page == p.number + 1]
        for b in p.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                txt = tables.clean("".join(s["text"] for s in ln["spans"]))
                r = pymupdf.Rect(ln["bbox"])
                mid = pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)
                if not txt or txt in running or txt.isdigit() or any(mid in bx for bx in boxes):
                    continue
                out.append((p.number + 1, r.y0, [round(x, 1) for x in r], txt))
    out.sort(key=lambda x: (x[0], x[1]))
    return out, running


def load(path, pages=None):
    """Tables (unstitched) with .kind/.title/.labels/.first, plus body lines and running lines."""
    tabs, st = tables.extract_tables(str(path), pages=pages, stitch=False)
    doc = pymupdf.open(str(path))
    try:
        lines, running = page_lines(doc, tabs)
    finally:
        doc.close()
    tabs.sort(key=lambda t: (t.page, t.bbox[1]))
    prev, li, per_page = None, 0, Counter()
    for t in tabs:
        per_page[t.page] += 1
        window = []
        while li < len(lines) and (lines[li][0], lines[li][1]) < (t.page, t.bbox[1]):
            window.append(lines[li][3]); li += 1
        window = window[-6:]
        t.labels, t.first = labels_of(t)
        if not window and prev is not None:          # continuation of the previous table
            t.kind, t.title, t.chain = prev.kind, prev.title, prev.chain
            if not any(t.labels) and t.ncols == prev.ncols:
                t.labels = prev.labels
        else:
            t.kind, t.title = section_kind(window), " / ".join(window)[-300:]
            t.chain = f"T{t.page}.{per_page[t.page]}"
        t.lab = align_labels(t.labels, t.body[t.first:])
        prev = t
    return tabs, lines, running, st


# ---------------------------------------------------------------- row parsers
CH_LABEL = re.compile(r"chainage|location|\bkm\b|\bfrom\b|\bto\b")


def lab_of(t, j):
    return (t.lab[j] if j < len(t.lab) else "").lower()


def classify_cells(t, row):
    """{role: [values]} using column labels."""
    out = {}
    for j, v in enumerate(row):
        if not v:
            continue
        lab = (t.lab[j] if j < len(t.lab) else "").lower()
        if re.search(r"skew", lab):
            role = "skew"
        elif re.search(r"vertical|clearance", lab) and "horizontal" not in lab:
            role = "vc"
        elif "height" in lab:
            role = "height"
        elif re.search(r"\bsr\b|service", lab) and "width" in lab or re.fullmatch(r"sr", lab.strip()):
            role = "width_sr"
        elif "width" in lab or re.search(r"\bmcw\b", lab):
            role = "width"
        elif "total" in lab and re.search(r"length|vent", lab):
            role = "overall"
        elif re.search(r"span|arrang|opening|\bnos\b|dia|pipes|^x$", lab):
            role = "span"
        elif re.search(r"crossing|name of", lab):
            role = "crossing"
        elif re.search(r"remark|new/|reconstruction|detail", lab):
            role = "remarks"
        elif "type" in lab:
            role = "subtype"
        elif re.search(r"chainage|location|\bkm\b", lab):
            role = "chainage"
        else:
            role = "other"
        out.setdefault(role, []).append(v)
    return out


def row_chainage(t, row):
    """First chainage in a chainage-labelled cell, else in any cell."""
    cells = [(j, v) for j, v in enumerate(row) if v]
    for pref in (True, False):
        for j, v in cells:
            if pref and not CH_LABEL.search(lab_of(t, j)):
                continue
            ch = chainage.parse(v, header_says_chainage=pref)
            if ch and "+" in ch.raw.replace(" ", "") or (ch and pref):
                return ch
    return None


def structure_record(t, i, row):
    cls = classify_cells(t, row)
    j = lambda k: " ".join(cls.get(k, []))
    ch = row_chainage(t, row)
    typ = t.kind
    if FAMILY.get(typ) == "culvert" or typ == "CULVERT":
        sub = (j("subtype") + " " + " ".join(row)).lower()
        typ = "PIPE" if re.search(r"pipe|\bdia\b", sub) else "BOX" if "box" in sub else \
            "SLAB" if "slab" in sub else typ
    span_txt = j("span")
    terms = parse_spans(span_txt) if span_txt.strip(" -") else []
    rec = {"table": t, "i": i, "page": t.row_page(i)[0], "type": typ, "type_family": FAMILY.get(typ),
           "chainage_m": ch.m if ch else None, "chainage_text": ch.raw if ch else None,
           "chainage_system": "existing" if ch and ch.system == "existing" else None,
           "has_span_col": any(re.search(r"span|arrang|opening|dia|pipes", l.lower()) for l in t.labels),
           "has_dims": any(re.search(r"span|arrang|opening|dia|pipes|width|length|clearance|skew|vent", l.lower())
                           for l in t.labels),
           "span_text": span_txt or None, "terms": terms,
           "span_arrangement": arrangement(terms) if terms else None,
           "n_spans": sum(n for n, _ in terms) if terms else None,
           "span_m": max(s for _, s in terms) if terms else None,
           "span_total_m": round(sum(n * s for n, s in terms), 3) if terms else None,
           "overall_length_m": num(j("overall")),
           "width_m": next((w for w in map(width, cls.get("width", [])) if w), None),
           "vertical_clearance_m": num(j("vc")),
           "height_m": num(j("height")),
           "skew_deg": skew(cls["skew"][0]) if cls.get("skew") else None,
           "disposition": disposition(j("remarks") + " " + j("subtype"), t.title),
           "crossing": j("crossing") or None,
           "section": t.title,
           "text": " | ".join(v for v in row if v)[:300]}
    rec["struct"] = f"{typ}@{rec['chainage_m']}" if typ and rec["chainage_m"] is not None else None
    return rec


ROAD_TAG = re.compile(r"\(\s*N\.?\s*H\.?\s*[-–]?\s*\d+[A-Z]?\s*\)", re.I)  # '409+810 (NH-44)': another road's chainage


COUNT = re.compile(r"\bnos\b|\bno\.|\bnumbers?\b|\bcount\b")
EXISTING = re.compile(r"exist|\bold\b")
DESIGN = re.compile(r"design|\bnew\b|propos")
SERIAL_LAB = re.compile(r"\b(?:sr|sl|s)\.?\s*no\b\.?|serial")
NOT_CW = re.compile(r"(?i)\brow\b|right\s+of\s+way|formation|\bland\b|corridor")   # widths that are not a road's
SUB = re.compile(r"(?i)\bsub\b|sub[\s-]*total|each\s+side|per\s+side")
CARRIED = re.compile(r"(?i)\b[cb]\s*/\s*f\b|carried|brought")
NUMCELL = re.compile(r"(?i)^\s*(\d[\d,]*(?:\.\d+)?)\s*(km|m)?\s*$")


def len_role(lab):
    """Length column role from its label: lhs | rhs | length (length or total) | count | None."""
    lab = lab.lower()
    if "width" in lab or "height" in lab:
        return None
    if COUNT.search(SERIAL_LAB.sub("", lab)):       # 'Total Nos' / 'No. of poles' (not 'Sr. No.')
        return "count"
    if re.search(r"\blhs\b|\bleft\b", lab):
        return "lhs"
    if re.search(r"\brhs\b|\bright\b", lab):
        return "rhs"
    return "length" if "length" in lab or "total" in lab else None


def numcell(v):
    """(value, half a unit of the last printed digit) of a whole-number cell ('12,840', '25.68 km' -> m), else None."""
    m = NUMCELL.match(v or "")
    if not m:
        return None
    k = 1000 if (m.group(2) or "").lower() == "km" else 1
    return float(m.group(1).replace(",", "")) * k, ranges._half_digit(m.group(1)) * k


def range_record(t, i, row):
    cls = classify_cells(t, row)
    text = " ".join(v for v in row if v)
    found = [(c, lab_of(t, j)) for j, v in enumerate(row) if v
             for c in chainage.find_all(v, header_says_chainage=bool(CH_LABEL.search(lab_of(t, j))))
             if "+" in c.raw or CH_LABEL.search(lab_of(t, j))]
    chs, alt = [c for c, _ in found], []
    # two From/To pairs whose headers say which is which: From/To = the design pair, the existing pair kept
    qual, q = [], ""   # a merged 'Existing / Design Chainage' header names only the From column: To inherits it
    for c, lab in found:
        q = "ex" if EXISTING.search(lab) else "de" if DESIGN.search(lab) else q if CH_LABEL.search(lab) else ""
        qual.append(q)
    ex = [c for (c, _), q in zip(found, qual) if q == "ex"]
    de = [c for (c, _), q in zip(found, qual) if q == "de"]
    if len(ex) >= 2 and len(de) >= 2:
        chs, alt = de, ex
    rec = {"table": t, "i": i, "kind": t.kind, "from_m": chs[0].m if len(chs) > 0 else None,
           "to_m": chs[1].m if len(chs) > 1 else None, "section": t.title, "text": text[:300],
           "alt_from_m": alt[0].m if len(alt) >= 2 else None, "alt_to_m": alt[1].m if len(alt) >= 2 else None,
           "ch_system": "other_road" if any(v and ROAD_TAG.search(v) and chainage.find_all(v) for v in row) else None}
    lhs = rhs = length = wid = side = height = count = wid_lab = None
    round_m, group = 0.5, ""
    for j, v in enumerate(row):
        lab = (t.lab[j] if j < len(t.lab) else "").lower()
        if not v or chainage.parse(v) and "+" in v:
            continue
        val = 0.0 if v.strip() in ("-", "–") else strict_num(v)
        role = len_role(lab)
        if re.search(r"side|\blhs\b.*\brhs\b", lab) and re.fullmatch(r"(?i)\s*(LHS|RHS|BHS|both(?: sides?)?)\s*", v):
            side = v.strip().upper()[:3].replace("BOT", "BHS")
        elif "width" in lab:
            if wid is None and not NOT_CW.search(lab):      # a ROW / formation width is not the road's width
                wid, wid_lab = num(v), lab
        elif "height" in lab:
            height = height if height is not None else num(v)
        elif role == "lhs":
            lhs = val
        elif role == "rhs":
            rhs = val
        elif role == "length" and val:
            length, round_m = val, ranges._half_digit(v.replace(",", ""))
        elif role == "count" and val is not None:
            count = val
        elif not group and re.search(r"[A-Za-z]{3}", v) and not re.search(r"\d", v) and \
                not re.search(r"remark|side", lab):
            group = v.strip()[:60]                     # first plain-text cell: the row's kind (barrier type ...)
    if side is None and (lhs or rhs):
        side = "BHS" if lhs and rhs else "LHS" if lhs else "RHS"
    tcs_cell = " ".join(v for j, v in enumerate(row) if v and "tcs" in lab_of(t, j))
    tcs = re.search(r"\b(?:TCS|Type)\s*[-–]?\s*\d+[A-Z]?\b", tcs_cell, re.I) or \
        re.search(r"\bTCS\s*[-–]?\s*\d+[A-Z]?\b", text)
    remarks = " ".join(cls.get("remarks", [])) or None
    rec.update(length_m=length, length_lhs_m=lhs, length_rhs_m=rhs, side=side, width_m=wid, width_label=wid_lab,
               height_m=height,
               count=count, round_m=round_m if length is not None else None, group=group, table_id=t.chain,
               tcs=(tcs_dwg.norm_tcs(tcs.string[tcs.start():]) or re.sub(r"\s", "", tcs.group(0)).replace("–", "-")) if tcs else None,
               remarks=remarks)
    if t.kind == "tcs_row":
        desc = [v for v in row if v and re.search(r"[a-z]{4}", v) and not re.match(r"(?i)TCS", v)]
        rec["description"] = max(desc, key=len) if desc else None
    return rec


def total_record(t, i, row):
    """Values of a Total row, each under its own column (see module notes), or None."""
    label = " ".join(v for v in row if v and not numcell(v))
    vals = [(j,) + numcell(v) for j, v in enumerate(row) if v and numcell(v)]
    if not vals or CARRIED.search(label):
        return None
    roles = {j: len_role(lab_of(t, j)) for j in range(len(t.lab)) if len_role(lab_of(t, j))}

    def role(j):           # merged cells print a total a column or two off its own column
        near = sorted((abs(k - j), k) for k in roles if abs(k - j) <= 2)
        return roles[near[0][1]] if near else None
    out = {}
    if len(vals) == 1:     # a single figure is the table's total (length / total column, or both sides)
        j, v, h = vals[0]
        out["count" if role(j) == "count" else "length"] = (v, h)
    else:
        for j, v, h in vals:
            if role(j):
                out[role(j)] = (v, h)
        out = out or {"length": vals[-1][1:]}
    return {"table": t, "i": i, "values": out, "label": label,
            "level": "grand" if re.search(r"(?i)grand", label) else "sub" if SUB.search(label) else "total",
            "section": t.title, "text": " | ".join(v for v in row if v)}


def side_labels(t):
    """A merged 'Length (m)' header over LHS / RHS leaves the LHS data column labelled 'Length' when only the RHS
    sub-header lines up: a plain length column just left of an RHS column, in a table with no LHS column, is LHS."""
    roles = [len_role(lab_of(t, j)) for j in range(len(t.lab))]
    if "rhs" in roles and "lhs" not in roles:
        r = roles.index("rhs")
        j = next((k for k in range(r - 1, -1, -1) if roles[k]), None)
        if j is not None and roles[j] == "length" and "total" not in lab_of(t, j):
            t.lab[j] = t.lab[j] + " LHS"


def is_range_table(t):
    """Most data rows give a From and a To chainage (not an existing/design chainage pair) running forwards."""
    recs = [range_record(t, i, r) for i, r in enumerate(t.body) if i >= t.first and is_data_row(r)
            and not is_total_row(r)]
    ok = [r for r in recs if r["from_m"] is not None and r["to_m"] is not None]
    fwd = sum(1 for r in ok if r["to_m"] > r["from_m"])
    exist = any("exist" in lab_of(t, j) for j in range(len(t.lab)) if CH_LABEL.search(lab_of(t, j)))
    return bool(ok) and not exist and len(ok) >= 0.6 * len(recs) and fwd >= 0.6 * len(ok)


def to_metres(recs, totals):
    """Generic tables: lengths in km -> m (the unit under which more rows agree with To - From)."""
    unit = ranges._infer_unit([(r["from_m"], r["to_m"], next((r[a] for a in ("length_m", "length_lhs_m",
                               "length_rhs_m") if r[a] is not None), None)) for r in recs
                               if r["from_m"] is not None and r["to_m"] is not None])
    if unit != "km":
        return
    for r in recs:
        for a in ("length_m", "length_lhs_m", "length_rhs_m", "round_m"):
            r[a] = None if r[a] is None else round(r[a] * 1000, 3)
    for tot in totals:
        tot["values"] = {k: (v if k == "count" else round(v * 1000, 3), h if k == "count" else h * 1000)
                         for k, (v, h) in tot["values"].items()}


def junction_record(t, i, row):
    ch = row_chainage(t, row)
    rec = {"table": t, "i": i, "chainage_m": ch.m if ch else None, "section": t.title,
           "kind": "major" if re.search(r"major", t.title or "", re.I) else
           "below_structure" if re.search(r"grade\s+separated", t.title or "", re.I) else
           "minor" if re.search(r"minor", t.title or "", re.I) else None}
    for j, v in enumerate(row):
        lab = (t.lab[j] if j < len(t.lab) else "").lower()
        if not v or v.strip() in "-–" or (chainage.parse(v) and "+" in v):
            continue
        key = ("category" if "category" in lab else "leads_left" if re.search(r"\bleft\b|\blhs\b", lab) else
               "leads_right" if re.search(r"\bright\b|\brhs\b", lab) else "median_opening" if "median" in lab
               else "crossroad_width_m" if "width" in lab else "type" if "type" in lab else None)
        if key and key not in rec:
            rec[key] = num(v) if key.endswith("_m") else v
    return rec


# ---------------------------------------------------------------- text facts
def text_facts(lines, running):
    """Project limits, stated length, lanes, ROW from body text (page header as fallback for limits)."""
    out = {"project": None, "length": None, "lanes": None, "row": []}
    for k, (page, _, bbox, txt) in enumerate(lines):
        two = txt + " " + (lines[k + 1][3] if k + 1 < len(lines) and lines[k + 1][0] == page else "")
        m = LIMITS.search(two)
        if m and m.start() < len(txt) and out["project"] is None:
            a, b = chainage.parse(m.group(1)), chainage.parse(m.group(2))
            if a and b and b.m > a.m:
                out["project"] = (a.m, b.m, page, bbox, m.group(0))
        m = LENGTH.search(two)
        if m and m.start() < len(txt) and out["length"] is None and out["project"]:
            out["length"] = (round(float(m.group(1)) * 1000), page, bbox, m.group(0))
        if out["lanes"] is None:
            m = LANES.search(txt) or LANES_TO.search(txt)
            if m:
                g = m.group(1).lower()
                out["lanes"] = (WORDNUM.get(g) or int(g), page, bbox, m.group(0))
        if ROW_RE.search(txt):
            w = re.search(r"(\d+(?:\.\d+)?)\s*m\b", txt[ROW_RE.search(txt).start():])
            ref = re.search(r"(?i)schedule\s*[-–]?\s*A\b", two)
            if w or ref:
                out["row"].append((float(w.group(1)) if w else None, "SCHEDULE_A" if ref else None, page, bbox,
                                   two[:200]))
    if out["project"] is None:
        for txt in sorted(running):
            m = LIMITS.search(txt)
            if m:
                a, b = chainage.parse(m.group(1)), chainage.parse(m.group(2))
                if a and b and b.m > a.m:
                    out["project"] = (a.m, b.m, 1, None, m.group(0))
                    break
    return out


# ---------------------------------------------------------------- whole document
def parse(path, pages=None):
    """Pure parse (no DB): dict of record lists + stats."""
    tabs, lines, running, st = load(path, pages)
    res = {"structures": [], "candidates": 0, "ranges": [], "junctions": [], "totals": [], "counts": [],
           "facilities": [], "stats": st, "tables": tabs}
    for t in tabs:
        body = t.body
        rkind = t.kind if t.kind in RANGE_KINDS else "range_row" if t.kind in (None, "other") and is_range_table(t) \
            else None
        if rkind:
            side_labels(t)
        recs, tots = [], []
        for i in range(t.first, len(body)):
            row = body[i]
            if is_total_row(row) and rkind:
                tot = total_record(t, i, row)
                if tot:
                    tots.append(dict(tot, kind=rkind))
                continue
            if is_total_row(row):
                vals = [num(v) for v in row[1:] if num(v) is not None]
                if vals and t.kind and t.kind != "other":
                    res["totals"].append({"table": t, "i": i, "kind": t.kind, "value": vals[-1],
                                          "section": t.title, "text": " | ".join(v for v in row if v)})
                continue
            if not is_data_row(row):
                continue
            text = " ".join(v for v in row if v)
            for rx, k in FACILITY:
                ch = row_chainage(t, row)
                if rx.search(text) and ch:
                    res["facilities"].append({"table": t, "i": i, "type": k, "chainage_m": ch.m, "text": text})
            if t.kind in FAMILY:
                rec = structure_record(t, i, row)
                # a list without dimensions (e.g. repair details) re-mentioning a listed structure is no new entry
                if not rec["has_dims"] and any(o["struct"] == rec["struct"] and o["table"] is not t
                                               for o in res["structures"]):
                    continue
                res["candidates"] += 1
                res["structures"].append(rec)
            elif t.kind == "summary":
                name = " ".join(v for v in row[1:] if v and not re.fullmatch(r"[\d.\s-]+", v))
                k, _ = first_kind(name, SUMMARY_NAMES)
                n = [v for v in row[1:] if re.fullmatch(r"\d+", v or "")]
                if k:
                    res["counts"].append({"table": t, "i": i, "type": k, "count": int(n[0]) if n else 0,
                                          "text": text})
            elif rkind:
                recs.append(dict(range_record(t, i, row), kind=rkind))
            elif t.kind == "junction":
                res["junctions"].append(junction_record(t, i, row))
        if rkind == "range_row":
            to_metres(recs, [x for x in tots if not re.search(r"(?i)\dkm\b|\d\s+km\b", x["text"])])
        res["ranges"] += recs
        res["totals"] += tots
    for tot in res["totals"]:             # a plain Total in a table that also states a Grand Total is a sub-total
        if tot.get("level") == "total":
            grand = any(o.get("level") == "grand" and o["table"].chain == tot["table"].chain for o in res["totals"])
            tot["level"] = "sub" if grand else "grand"
    for page, _, bbox, txt in lines:
        for rx, k in FACILITY:
            ch = chainage.parse(txt)
            if rx.search(txt) and ch and "+" in ch.raw:
                res["facilities"].append({"page": page, "bbox": bbox, "type": k, "chainage_m": ch.m, "text": txt})
    seen, facs = set(), []
    for f in res["facilities"]:
        if (f["type"], f["chainage_m"]) not in seen:
            seen.add((f["type"], f["chainage_m"])); facs.append(f)
    res["facilities"] = facs
    res["text"] = text_facts(lines, running)
    return res


def tcs_legend(ranges):
    out = {}
    for r in ranges:
        if r["kind"] == "tcs_row" and r.get("tcs") and r.get("description") and r["tcs"] not in out:
            d = r["description"]
            attrs = {"description": d}
            m = re.search(r"(?i)\b(two|four|six|eight|[2468])[\s-]*lane", d)
            if m:
                g = m.group(1).lower()
                attrs["lanes"] = WORDNUM.get(g) or int(g)
            for kind in ("service", "slip"):
                w = re.search(rf"(?i)(\d+(?:\.\d+)?)\s*m\s+{kind}\s+road", d)
                if w:
                    attrs[f"{kind}_road_width_m"] = (float(w.group(1)), "m")
            out[r["tcs"]] = (r, attrs)
    return out


STRUCT_ATTRS = [("type", None), ("type_family", None), ("chainage_m", "m"), ("chainage_system", None),
                ("span_arrangement", None), ("n_spans", None), ("span_m", "m"), ("span_total_m", "m"),
                ("overall_length_m", "m"), ("width_m", "m"), ("vertical_clearance_m", "m"), ("height_m", "m"),
                ("skew_deg", "deg"), ("disposition", None), ("crossing", None)]
RANGE_ATTRS = [("from_m", "m"), ("to_m", "m"), ("length_m", "m"), ("length_lhs_m", "m"), ("length_rhs_m", "m"),
               ("alt_from_m", "m"), ("alt_to_m", "m"),
               ("side", None), ("width_m", "m"), ("width_label", None), ("height_m", "m"), ("count", None), ("round_m", "m"),
               ("group", None), ("table_id", None), ("tcs", None), ("remarks", None), ("ch_system", None)]
TOTAL_ATTRS = {"length": "stated_total_m", "lhs": "stated_total_lhs_m", "rhs": "stated_total_rhs_m",
               "count": "stated_total_count"}
JUNCTION_ATTRS = [("chainage_m", "m"), ("type", None), ("category", None), ("leads_left", None),
                  ("leads_right", None), ("median_opening", None), ("crossroad_width_m", "m"), ("kind", None)]


def _attrs(rec, spec):
    return {a: (rec.get(a), u) for a, u in spec if rec.get(a) not in (None, "")}


def extract(c, doc, path, pages=None):
    """Write Schedule B facts; returns numeric stats. Never raises on bad input."""
    try:
        res = parse(path, pages)
    except Exception:
        return {"structures": 0, "facts": 0, "not_read": 1}
    return store(c, doc, res)


def store(c, doc, res):
    """Write a parse() result as facts; returns numeric stats."""
    st = {"structures": 0, "ranges": 0, "junctions": 0, "totals": 0, "facilities": 0, "facts": 0, "not_read": 0}
    kw = {"extractor": EXTRACTOR}
    st["cells"] = tables.store_cells(c, doc["id"], res.get("tables", []))   # every cell, named in a fact or not
    for r in res["structures"]:
        st["facts"] += emit(c, doc, r["table"], r["i"], "structure", _attrs(r, STRUCT_ATTRS),
                            chainage_m=r["chainage_m"], struct=r["struct"], section=r["section"][:120], **kw)
        st["structures"] += 1
    for r in res["ranges"]:
        st["facts"] += emit(c, doc, r["table"], r["i"], r["kind"], _attrs(r, RANGE_ATTRS),
                            chainage_m=r["from_m"], section=r["section"][:120],
                            struct=r["table"].chain if r["kind"] == "range_row" else None, **kw)
        st["ranges"] += 1
    for tcs, (r, attrs) in tcs_legend(res["ranges"]).items():
        st["facts"] += emit(c, doc, r["table"], r["i"], "tcs_type", attrs, struct=tcs, **kw)
    for r in res["junctions"]:
        st["facts"] += emit(c, doc, r["table"], r["i"], "junction", _attrs(r, JUNCTION_ATTRS),
                            chainage_m=r["chainage_m"], section=r["section"][:120], **kw)
        st["junctions"] += 1
    for r in res["totals"]:
        if "values" in r:                 # range table: each figure under its own column
            v = r["values"]
            attrs = {TOTAL_ATTRS[k]: (x, None if k == "count" else "m") for k, (x, _) in v.items()}
            attrs.update(total_level=r["level"], table_id=r["table"].chain,
                         round_m=next((h for k, (_, h) in v.items() if k != "count"), None))
        else:
            attrs = {"stated_total_m": (r["value"], "m")}
        st["facts"] += emit(c, doc, r["table"], r["i"], r["kind"], attrs, section=r["section"][:120],
                            struct=r["table"].chain if r["kind"] == "range_row" else None, **kw)
        st["totals"] += 1
    for r in res["counts"]:
        st["facts"] += emit(c, doc, r["table"], r["i"], "structure_count", {"stated_count": r["count"]},
                            struct=r["type"], **kw)
        st["totals"] += 1
    for r in res["facilities"]:
        if "table" in r:
            st["facts"] += emit(c, doc, r["table"], r["i"], "facility", {"type": r["type"]},
                                chainage_m=r["chainage_m"], **kw)
        else:
            db.add_fact(c, doc["id"], "facility", "type", r["type"], page=r["page"], bbox=r["bbox"],
                        chainage_m=r["chainage_m"], text=r["text"][:300], source_role=doc["role"], **kw)
            st["facts"] += 1
        st["facilities"] += 1
    tx = res["text"]
    role = doc["role"]

    def fact(entity, attr, value, item, unit=None):
        db.add_fact(c, doc["id"], entity, attr, value, page=item[-3], bbox=item[-2], text=item[-1],
                    unit=unit, source_role=role, **kw)
        st["facts"] += 1
    if tx["project"]:
        fact("project", "start_m", tx["project"][0], tx["project"], "m")
        fact("project", "end_m", tx["project"][1], tx["project"], "m")
    if tx["length"]:
        fact("project", "length_m", tx["length"][0], tx["length"], "m")
    if tx["lanes"]:
        fact("param", "lanes", tx["lanes"][0], tx["lanes"])
    for w, ref, *loc in tx["row"]:
        if w is not None:
            fact("row_width", "width_m", w, loc, "m")
        if ref:
            fact("row_width", "reference", ref, loc)
    st["project_limits_found"] = int(tx["project"] is not None)
    st["candidates"] = res["candidates"]
    c.commit()
    return st


if __name__ == "__main__":
    from samanvay.extract import schedtab
    sys.exit(schedtab.cli(sys.modules[__name__], "SCHEDULE_B"))
