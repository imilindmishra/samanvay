"""Source-level mutation suite (T-35, research/eval_design.md §5): plant one known error in a COPY of a source file.

mutate.py --src DIR --out DIR [--types M1-M10] [--k 10] [--seed 42] [--base-db DB]
Writes <out>/<type>_<nn>.<ext> and <out>/manifest.json; eval/mutation_score.py runs the pipeline per mutant.
The source folder is only read. Targets are chosen from the facts the current extractors read from the ORIGINAL file
(cli._process in a child process), so every mutation hits a value the pipeline actually reads; candidates are
shuffled with the seed and tried in order until K mutants are made (a candidate whose token cannot be found or
re-read is skipped and counted).

| Type | File (role)    | Mutation                                                                    | Expected family        |
| M1   | SCHEDULE_B     | structure chainage cell shifted by +-100..900 m (PDF redact + re-insert)    | CHAINAGE / STRUCTURE   |
| M2   | SCHEDULE_B     | first span of a span arrangement changed by 15-40 %                         | STRUCTURE / DIMENSION  |
| M3   | SCHEDULE_B     | a structure row redacted (table lines kept)                                 | STRUCTURE              |
| M4   | TCS_DRAWINGS   | a verified element width x 0.5..0.8, every copy on its dimension line       | DIMENSION / CROSS-PARAM|
| M5   | COST_ESTIMATE  | a constant quantity or rate x 0.5..0.9 or 1.1..1.5 (amount formula kept)    | BOQ                    |
| M6   | COST_ESTIMATE  | an amount formula overwritten with a constant (x 0.5..0.95 or 1.05..1.5)    | BOQ                    |
| M7   | COST_ESTIMATE  | a bill row duplicated below the last used row of its sheet                  | BOQ                    |
| M8   | CURVE_REPORT   | a horizontal radius set below the smallest code minimum (x 0.4..0.9)        | GEOMETRY               |
| M9   | MAIN_REPORT    | one design-speed mention changed to another standard speed                  | CROSS-PARAM            |
| M10  | ALIGNMENT_KMZ  | centreline end vertex pushed out along the last segment by 2*tol..900 m     | CHAINAGE (C33)         |
| M11  | MAIN_REPORT    | one cost mention (TPC or civil cost) x 0.85..0.97 or 1.03..1.15             | CROSS-PARAM (C07)      |
| M12  | SCHEDULE_B     | a From-To-Length row's stated length changed by 15-40 % (at least 20 m)     | CHAINAGE (C42)         |
| M13  | SCHEDULE_D     | a range table's stated Total changed by 15-40 % (at least 20 m)             | CHAINAGE (C42)         |

PDF: PyMuPDF redaction of the token only (images and line art kept), new text in Helvetica at the old size and
baseline, then re-read to verify. XLSX: the cell is patched in the sheet XML of the zip, everything else
byte-identical. Cached values: SAMANVAY reads cached values, and openpyxl load+save would drop every cached formula
result, so openpyxl is used only to read (formula text of a row for M7) and the XML patch keeps all other cached values
as they were, as if the workbook had been saved without recalculation. Hence M5 models a quantity/rate edited
while the amount (formula kept) still shows the old result; M6 a typed amount among formulas; M7 a copied row whose
formulas (verbatim) and cached values evaluate to the same numbers as the original row. KMZ: the coordinate token in
the KML is rewritten. Mutations are synthetic errors: they test the pipeline end-to-end from the source files.
"""
import argparse, io, json, math, random, re, shutil, sys, zipfile
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf  # noqa: E402

from samanvay import chainage, cli, ingest  # noqa: E402

TYPES = {  # type -> (role, expected rule families)
    "M1": ("SCHEDULE_B", ["CHAINAGE", "STRUCTURE"]), "M2": ("SCHEDULE_B", ["STRUCTURE", "DIMENSION"]),
    "M3": ("SCHEDULE_B", ["STRUCTURE"]), "M4": ("TCS_DRAWINGS", ["DIMENSION", "CROSS-PARAM"]),
    "M5": ("COST_ESTIMATE", ["BOQ"]), "M6": ("COST_ESTIMATE", ["BOQ"]), "M7": ("COST_ESTIMATE", ["BOQ"]),
    "M8": ("CURVE_REPORT", ["GEOMETRY"]), "M9": ("MAIN_REPORT", ["CROSS-PARAM"]), "M10": ("ALIGNMENT_KMZ", ["CHAINAGE"]),
    "M11": ("MAIN_REPORT", ["CROSS-PARAM"]), "M12": ("SCHEDULE_B", ["CHAINAGE"]), "M13": ("SCHEDULE_D", ["CHAINAGE"])}
MAX_SRC_BYTES = 100 * 1024 * 1024  # ponytail: large drawing sets are never mutation targets (memory)
WIDTHS = {"carriageway_m", "paved_shoulder_m", "earthen_shoulder_m", "median_m", "service_road_m", "lane_width_m"}
SPEEDS = (60, 80, 100, 120)
LABELS = {"carriageway_m": r"^CARR\w*WAY", "paved_shoulder_m": r"^PAVED", "earthen_shoulder_m": r"^(EARTHEN|GRANULAR)",
          "median_m": r"^MEDIAN", "service_road_m": r"^(SERVICE|SLIP)", "lane_width_m": r"^LANE"}
_SPAN = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:\.\d+)?)", re.I)


class Skip(Exception):
    """This candidate cannot be mutated (token not found, not re-readable, formula cell, ...)."""


def parse_types(s):
    out = []
    for part in s.split(","):
        a, _, b = part.strip().upper().partition("-")
        out += [f"M{i}" for i in range(int(a[1:]), int((b or a)[1:]) + 1)] if b else [a]
    bad = [t for t in out if t not in TYPES]
    if bad:
        raise SystemExit(f"unknown mutation type(s): {bad}")
    return out


def rule_params(rule_id):
    from samanvay.rules.engine import load_rules
    return next(r["params"] for r in load_rules()[0] if r["id"] == rule_id)


def process(path):
    """cli._process(path) in a fresh child process (its memory is freed when it exits)."""
    with ProcessPoolExecutor(1, mp_context=get_context("fork")) as ex:
        return ex.submit(cli._process, str(path)).result()


def facts_of(path):
    """Facts the current extractors read from one file."""
    doc, _, ex, fa, _, _ = process(path)
    xs = {r[0]: dict(zip(("id",) + cli.EXTRACT_COLS, r)) for r in ex}
    out = []
    for r in fa:
        f = dict(zip(("extract_id",) + cli.FACT_COLS, r))
        x = xs.get(f["extract_id"], {})
        f.update({k: x.get(k) for k in cli.EXTRACT_COLS}, bbox=json.loads(x["bbox"]) if x.get("bbox") else None)
        out.append(f)
    return doc["role"], out


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- PDF
def _span_at(page, rect):
    for b in page.get_text("dict", clip=rect)["blocks"]:
        for ln in b.get("lines", []):
            for s in ln["spans"]:
                if s["text"].strip():
                    return s["size"], s["origin"], ln["dir"]
    return rect.height * 0.8, (rect.x0, rect.y1 - rect.height * 0.2), (1, 0)


def _inner(r):
    """rect shrunk across the text line (15 % each side), so the neighbouring lines are never touched."""
    if r.width < r.height:
        return pymupdf.Rect(r.x0 + r.width * 0.15, r.y0 + 0.2, r.x1 - r.width * 0.15, r.y1 - 0.2)
    return pymupdf.Rect(r.x0 + 0.2, r.y0 + r.height * 0.15, r.x1 - 0.2, r.y1 - r.height * 0.15)


def pdf_replace(src, dst, page_no, edits):
    """edits [(rect, new text or '')]: redact the text in each rect (images and line art kept), insert the new text in
    Helvetica at the old size, baseline and direction; the page is re-read to verify (Skip otherwise).
    Coordinates are visible-page coordinates (as get_text gives them), rotated pages included."""
    doc = pymupdf.open(src)
    page = doc[page_no - 1]
    todo = []
    for rect, new in edits:
        rect = pymupdf.Rect(rect)
        todo.append((rect, new) + _span_at(page, rect))
        page.add_redact_annot(_inner(rect))
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
    for i, (rect, new, size, origin, d) in enumerate(todo):
        if new:   # a longer text is set smaller so it never runs into the next word
            room = rect.width if abs(d[0]) >= abs(d[1]) else rect.height
            size = min(size, size * room / max(pymupdf.get_text_length(new, "helv", size), 1e-6))
            todo[i] = (rect, new, size, origin, d)
            page.insert_text(origin, new, fontsize=size, fontname="helv",
                             rotate=round(math.degrees(math.atan2(-d[1], d[0]))) % 360)
    for rect, new, size, origin, d in todo:
        w = pymupdf.get_text_length(new, "helv", size) if new else 0   # new text may run past the old box
        box = rect | (origin[0] + d[0] * w, origin[1] + d[1] * w)
        got = "".join(w[4] for w in page.get_text("words", clip=_inner(box)))
        if got != new.replace(" ", ""):
            doc.close()
            raise Skip(f"page re-read gives {got!r}")
    doc.save(dst, garbage=3, deflate=True)
    doc.close()


def _cells(f):
    return [s.strip() for s in str(f["text"] or "").split(" | ")]


def _find(src, page_no, token, clip):
    with pymupdf.open(src) as doc:
        hits = doc[page_no - 1].search_for(token, clip=pymupdf.Rect(clip))
    if not hits:
        raise Skip("token not found")
    return hits[0]


def m1_chainage(f, src, dst, rng, ctx):
    m = int(f["value"])
    tok = next((t for t in _cells(f) if (p := chainage.parse(t)) and p.m == m), None)
    if tok is None:
        raise Skip("chainage cell not in row text")
    new = max(0, m + rng.choice((-1, 1)) * rng.randint(100, 900))
    txt = f"{new // 1000}+{new % 1000:03d}" if "+" in tok else f"{new / 1000:.3f}"
    pdf_replace(src, dst, f["page"], [(_find(src, f["page"], tok, f["bbox"]), txt)])
    return f"chainage {m} -> {new} m", {"chainages": [m, new], "page": f["page"]}


def m2_span(f, src, dst, rng, ctx):
    want = [(int(n), float(x)) for n, x in _SPAN.findall(str(f["value"]))][:1]
    with pymupdf.open(src) as doc:   # words of the row: the arrangement may sit in one cell or across several
        words = doc[f["page"] - 1].get_text("words", clip=pymupdf.Rect(f["bbox"]), sort=True)
    line, pos = "", []
    for w in words:
        pos.append((len(line), w))
        line += w[4] + " "
    mt = next((m for m in _SPAN.finditer(line) if [(int(m.group(1)), float(m.group(2)))] == want), None)
    if mt is None:
        raise Skip("span arrangement not in row words")
    st, w = next((st, w) for st, w in pos if st <= mt.start(2) < st + len(w[4]))
    s, dec = float(mt.group(2)), len(mt.group(2).partition(".")[2])
    s2 = round(s * (1 + rng.choice((-1, 1)) * rng.uniform(0.15, 0.4)), dec)
    if s2 == s or s2 <= 0:
        s2 = s + 10 ** -dec
    a, b = mt.start(2) - st, min(mt.end(2) - st, len(w[4]))
    pdf_replace(src, dst, f["page"], [(w[:4], w[4][:a] + f"{s2:.{dec}f}" + w[4][b:])])
    return f"span {s:g} -> {s2:g} m", {"chainages": [f["key_chainage_m"]], "page": f["page"]}


def m3_row(f, src, dst, rng, ctx):
    pdf_replace(src, dst, f["page"], [(f["bbox"], "")])
    return "structure row removed", {"chainages": [int(f["value"])], "page": f["page"]}


def m4_width(f, src, dst, rng, ctx):
    tok = str(f["text"]).strip()
    old = float(f["value"])
    new = round(old * rng.uniform(0.5, 0.8) * 20) / 20
    mm = "." not in tok and abs(float(tok) - old * 1000) < 1e-6
    txt = str(int(round(new * 1000))) if mm else f"{new:.{len(tok.partition('.')[2])}f}"
    with pymupdf.open(src) as doc:
        words = doc[f["page"] - 1].get_text("words")
    mid = lambda w: ((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
    labels = [(mid(w), a) for w in words for a, rx in LABELS.items() if re.search(rx, w[4], re.I)]
    near = lambda w: min(labels, key=lambda la: math.dist(la[0], mid(w)), default=((1e9, 1e9), None))
    # every copy of the value whose nearest element label is this element (the reader's two-token rule)
    rects = [pymupdf.Rect(w[:4]) for w in words if w[4] == tok and near(w)[1] == f["attribute"]
             and math.dist(near(w)[0], mid(w)) < 40]
    if not rects:
        raise Skip("width token not found")
    pdf_replace(src, dst, f["page"], [(r, txt) for r in rects])
    return f"{f['key_struct']} {f['attribute']} {old:g} -> {new:g} m ({len(rects)} copies)", {"page": f["page"]}


def m9_speed(f, src, dst, rng, ctx):
    old = int(float(f["value"]))
    with pymupdf.open(src) as doc:
        words = doc[f["page"] - 1].get_text("words", clip=pymupdf.Rect(f["bbox"]))
    i = next((i for i, w in enumerate(words) if re.search(r"(?i)speed", w[4])), None)
    rx = re.compile(rf"(?<!\d){old}(?!\d)")
    w = next((w for w in words[(i or 0):] if rx.search(w[4])), None)
    if w is None:
        raise Skip("speed word not found")
    new = ctx["speed"]
    pdf_replace(src, dst, f["page"], [(w[:4], rx.sub(str(new), w[4], count=1))])
    return f"design speed {old} -> {new} km/h", {"page": f["page"]}


def _scale_number(f, src, factor, units=(1,)):
    """Replace the number in the fact's box that reads as its value (in any of `units` per stored unit), scaled by
    factor, keeping its decimals and thousands commas. Returns (old token, new token)."""
    old = float(f["value"])
    with pymupdf.open(src) as doc:
        words = doc[f["page"] - 1].get_text("words", clip=pymupdf.Rect(f["bbox"]))
    for w in words:
        tok = w[4].strip("(),;:")
        try:
            v = float(tok.replace(",", ""))
        except ValueError:
            continue
        dec = len(tok.partition(".")[2])
        if not any(abs(v * u - old) <= 0.5 * 10 ** -dec * u + 1e-9 for u in units):
            continue
        new = round(v * factor, dec)
        if new == v:
            raise Skip("change below the printed precision")
        txt = f"{new:,.{dec}f}" if "," in tok else f"{new:.{dec}f}"
        start = w[4].index(tok)
        pdf_replace(src, f["_dst"], f["page"], [(w[:4], w[4][:start] + txt + w[4][start + len(tok):])])
        return tok, txt
    raise Skip("value not found in its box")


def m11_cost(f, src, dst, rng, ctx):
    old, new = _scale_number(dict(f, _dst=dst), src, 1 + rng.choice((-1, 1)) * rng.uniform(0.03, 0.15))
    return f"{f['attribute']} mention {old} -> {new}", {"page": f["page"]}


def _length_factor(f, rng):
    v = float(f["value"])
    d = max(20.0, v * rng.uniform(0.15, 0.4))
    return 1 + rng.choice((-1, 1)) * d / v if v > d else 1 + d / v


def m12_length(f, src, dst, rng, ctx):
    old, new = _scale_number(dict(f, _dst=dst), src, _length_factor(f, rng), units=(1, 1000))
    return f"{f['entity']} row length {old} -> {new}", {"chainages": [f["key_chainage_m"]], "page": f["page"]}


def m13_total(f, src, dst, rng, ctx):
    old, new = _scale_number(dict(f, _dst=dst), src, _length_factor(f, rng), units=(1, 1000))
    return f"range table Total {old} -> {new}", {"page": f["page"]}


# ---------------------------------------------------------------- XLSX (sheet XML patch)
def _sheet_part(z, sheet):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rid = next(s.get(f"{{{ns['r']}}}id") for s in wb.iter(f"{{{ns['m']}}}sheet") if s.get("name") == sheet)
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    tgt = next(r.get("Target") for r in rels if r.get("Id") == rid)
    return tgt.lstrip("/") if tgt.startswith("/") else "xl/" + tgt


def _cell(xml, ref):
    m = re.search(rf'<c r="{ref}"(?=[\s/>])[^>]*?(?:/>|>.*?</c>)', xml, re.S)
    if m is None:
        raise Skip(f"cell {ref} not in sheet XML")
    return m


def _new_cell(old_xml, ref, value):
    s = re.search(r'\ss="(\d+)"', old_xml.split(">", 1)[0])
    st = f' s="{s.group(1)}"' if s else ""
    if isinstance(value, str):
        return f'<c r="{ref}"{st} t="inlineStr"><is><t>{escape(value)}</t></is></c>'
    return f'<c r="{ref}"{st}><v>{value!r}</v></c>'


def xlsx_patch(src, dst, sheet, fn):
    """fn(sheet_xml) -> new sheet_xml; every other zip member copied unchanged."""
    with zipfile.ZipFile(src) as z:
        part = _sheet_part(z, sheet)
        new = fn(z.read(part).decode("utf-8"))
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
            for it in z.infolist():
                out.writestr(it, new.encode("utf-8") if it.filename == part else z.read(it.filename))


def _rows(f):
    return [int(re.sub(r"\D", "", f["cell"]))]


def m5_qty_rate(item, src, dst, rng, ctx):
    attr = rng.choice([a for a in ("qty", "rate") if a in item])
    f = item[attr]
    old = float(f["value"])
    new = round(old * (rng.uniform(1.1, 1.5) if rng.random() < 0.5 else rng.uniform(0.5, 0.9)), 2)

    def fn(xml):
        m = _cell(xml, f["cell"])
        if "<f" in m.group(0):
            raise Skip("formula cell")
        return xml[:m.start()] + _new_cell(m.group(0), f["cell"], new) + xml[m.end():]
    xlsx_patch(src, dst, f["sheet"], fn)
    return f"{attr} {f['sheet']}!{f['cell']} {old:g} -> {new:g}", {"sheet": f["sheet"], "rows": _rows(f)}


def m6_amount(item, src, dst, rng, ctx):
    f = item["amount"]
    old = float(f["value"])
    new = round(old * (rng.uniform(1.05, 1.5) if rng.random() < 0.5 else rng.uniform(0.5, 0.95)), 2)

    def fn(xml):
        m = _cell(xml, f["cell"])
        fm = re.search(r"<f[^>]*>", m.group(0))
        if fm is None or "ref=" in fm.group(0):   # constant already, or master of a shared/array formula
            raise Skip("not a plain formula cell")
        return xml[:m.start()] + _new_cell(m.group(0), f["cell"], new) + xml[m.end():]
    xlsx_patch(src, dst, f["sheet"], fn)
    return f"amount {f['sheet']}!{f['cell']} formula -> constant {new:g}", {"sheet": f["sheet"], "rows": _rows(f)}


def m7_duplicate(item, src, dst, rng, ctx):
    import openpyxl
    from openpyxl.utils import column_index_from_string
    f = item["description"]
    r = _rows(f)[0]
    wb = openpyxl.load_workbook(src, read_only=True)
    formulas = next(wb[f["sheet"]].iter_rows(min_row=r, max_row=r, values_only=True))
    wb.close()
    box = {}

    def fn(xml):
        rows = list(re.finditer(r'<row r="(\d+)"[^>]*?(?:/>|>(.*?)</row>)', xml, re.S))
        orig = next((m for m in rows if int(m.group(1)) == r), None)
        if orig is None:
            raise Skip("row not in sheet XML")
        n = max(int(m.group(1)) for m in rows if m.group(2) and re.search(r"<v>|<is>", m.group(2))) + 1
        cells = []
        for c in re.finditer(r'<c r="([A-Z]+)\d+"([^>]*?)(?:/>|>(.*?)</c>)', orig.group(2) or "", re.S):
            col, attrs, body = c.group(1), c.group(2), c.group(3) or ""
            if "<f" in body:
                fx = formulas[column_index_from_string(col) - 1]
                if not (isinstance(fx, str) and fx.startswith("=")):
                    raise Skip("formula text not readable")
                v = re.search(r"<v>.*?</v>", body, re.S)
                body = f"<f>{escape(fx[1:])}</f>" + (v.group(0) if v else "")
            cells.append(f'<c r="{col}{n}"{attrs}>{body}</c>' if body else f'<c r="{col}{n}"{attrs}/>')
        head = re.sub(r'\sr="\d+"', f' r="{n}"', orig.group(0).split(">", 1)[0].rstrip("/"), count=1)
        row = head + ">" + "".join(cells) + "</row>"
        at = next((m for m in rows if int(m.group(1)) >= n), None)
        if at is None:
            xml = xml.replace("</sheetData>", row + "</sheetData>", 1)
        elif int(at.group(1)) == n:
            xml = xml[:at.start()] + row + xml[at.end():]
        else:
            xml = xml[:at.start()] + row + xml[at.start():]
        dim = re.search(r'<dimension ref="([A-Z]+\d+):([A-Z]+)(\d+)"', xml)
        if dim and int(dim.group(3)) < n:
            xml = xml[:dim.start()] + f'<dimension ref="{dim.group(1)}:{dim.group(2)}{n}"' + xml[dim.end():]
        box["n"] = n
        return xml
    xlsx_patch(src, dst, f["sheet"], fn)
    return f"row {f['sheet']}!{r} duplicated at row {box['n']}", {"sheet": f["sheet"], "rows": [r, box["n"]]}


def m8_radius(f, src, dst, rng, ctx):
    p = ctx["c09"]
    new = round(min(v for k, v in p.items() if k.startswith("radius_absolute")) * rng.uniform(0.4, 0.9), 3)

    def fn(xml):
        m = _cell(xml, f["cell"])
        if "<f" in m.group(0):
            raise Skip("formula cell")
        txt = str(f["text"] or "")
        val = f"{new:.3f}m" if txt.endswith("m") else new
        return xml[:m.start()] + _new_cell(m.group(0), f["cell"], val) + xml[m.end():]
    xlsx_patch(src, dst, f["sheet"], fn)
    return f"radius {float(f['value']):g} -> {new:g} m", {"chainages": [f["key_chainage_m"]], "sheet": f["sheet"],
                                                          "rows": _rows(f)}


# ---------------------------------------------------------------- KMZ
def m10_kmz(f, src, dst, rng, ctx):
    from samanvay.extract import kmz
    from statistics import median
    lines, _, _ = kmz.read_kml(src)
    polys = [u for _, ls in lines for u in ls] if f["value"] == "(all line placemarks)" or len(lines) == 1 else \
        next(ls for name, ls in lines if name == f["value"])
    proj = kmz.Proj(median(p[1] for _, ls in lines for u in ls for p in u[:1]))
    verts = kmz.chain(polys, proj)[0][0]
    if rng.random() < 0.5:
        verts = verts[::-1]
    end = verts[-1]
    prev = next((v for v in reversed(verts) if kmz.hav(v, end) > 1), None)
    if prev is None:
        raise Skip("degenerate chain")
    d = rng.uniform(2 * ctx["c33"]["length_tol_m"], 900)
    k = math.cos(math.radians(end[1]))
    ux, uy = (end[0] - prev[0]) * k, end[1] - prev[1]
    n = math.hypot(ux, uy)
    deg = d / (math.pi / 180 * kmz.R_EARTH)
    new = (end[0] + ux / n * deg / k, end[1] + uy / n * deg)
    with zipfile.ZipFile(src) as z:
        name = next(x for x in z.namelist() if x.lower().endswith(".kml"))
        kml = z.read(name).decode("utf-8")

        def sub(m):
            lo, la = float(m.group(1)), float(m.group(2))
            if abs(lo - end[0]) > 1e-12 or abs(la - end[1]) > 1e-12:
                return m.group(0)
            dec = len(m.group(1).partition(".")[2]) or 8
            return f"{new[0]:.{dec}f},{new[1]:.{dec}f}{m.group(3) or ''}"
        kml2, hits = re.subn(r"(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)(,-?\d+(?:\.\d+)?)?", sub, kml)
        if kml2 == kml:
            raise Skip("end vertex not found in KML")
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as out:
            for it in z.infolist():
                out.writestr(it, kml2.encode("utf-8") if it.filename == name else z.read(it.filename))
    return f"centreline end vertex moved out by {d:.0f} m", {}


# ---------------------------------------------------------------- candidates
def _items(facts):
    rows = {}
    for f in facts:
        if f["entity"] == "boq_item":
            rows.setdefault(f["key_struct"], {})[f["attribute"]] = f
    return list(rows.values())


def candidates(t, facts):
    """[(mutator, target)] in a stable order (the caller shuffles)."""
    sb = lambda a: [f for f in facts if f["entity"] == "structure" and f["attribute"] == a and f["bbox"] and f["page"]]
    full = lambda r: all(_num(r.get(a, {}).get("value")) for a in ("qty", "rate", "amount"))
    if t == "M1":
        return [(m1_chainage, f) for f in sb("chainage_m")]
    if t == "M2":
        return [(m2_span, f) for f in sb("span_arrangement")]
    if t == "M3":
        return [(m3_row, f) for f in sb("chainage_m")]
    if t == "M4":
        return [(m4_width, f) for f in facts if f["entity"] == "tcs_type" and f["attribute"] in WIDTHS
                and f["agreement"] == 1 and _num(f["value"]) and re.fullmatch(r"\d+(\.\d+)?", str(f["text"]).strip())]
    if t == "M5":
        return [(m5_qty_rate, r) for r in _items(facts) if full(r) and "amount_formula" in r]
    if t == "M6":
        return [(m6_amount, r) for r in _items(facts) if full(r) and "amount_formula" in r]
    if t == "M7":
        return [(m7_duplicate, r) for r in _items(facts) if full(r) and "description" in r]
    if t == "M8":
        return [(m8_radius, f) for f in facts if f["entity"] == "curve" and f["attribute"] == "radius_m"
                and _num(f["value"]) and f["sheet"] and f["cell"]]
    if t == "M9":
        return [(m9_speed, f) for f in facts if f["entity"] == "param" and f["attribute"] == "design_speed_kmph"
                and f["bbox"] and f["page"] and _num(f["value"])]
    if t == "M11":
        return [(m11_cost, f) for f in facts if f["entity"] == "param" and f["attribute"] in ("tpc_cr", "civil_cost_cr")
                and f["bbox"] and f["page"] and _num(f["value"])]
    if t == "M12":   # rows whose stated length agrees today, on roads that follow the main chainage
        from samanvay.rules.chainage import OWN_LENGTH
        by = {}
        for f in facts:
            by.setdefault(f["extract_id"], {})[f["attribute"]] = f
        out = []
        for r in by.values():
            ln, a, b = (r.get(k) for k in ("length_m", "from_m", "to_m"))
            if ln and a and b and ln["bbox"] and not OWN_LENGTH.search(ln["entity"]) and _num(ln["value"]) \
                    and _num(a["value"]) is not None and _num(b["value"]) is not None \
                    and abs(_num(ln["value"]) - abs(_num(b["value"]) - _num(a["value"]))) <= 1:
                out.append((m12_length, ln))
        return out
    if t == "M13":
        return [(m13_total, f) for f in facts if f["entity"] == "range_row" and f["attribute"] == "stated_total_m"
                and f["bbox"] and f["page"] and _num(f["value"])]
    if t == "M10":
        return [(m10_kmz, f) for f in facts if f["entity"] == "alignment" and f["attribute"] == "placemark"][:1]
    return []


def base_db_for(src, db_path):
    """db_path when its latest run holds exactly the files of src (rel_path + bytes), else None."""
    import sqlite3
    if not db_path or not Path(db_path).exists():
        return None
    c = sqlite3.connect(db_path)
    run = c.execute("SELECT max(run_id) FROM document").fetchone()[0]
    have = set(c.execute("SELECT rel_path, bytes FROM document WHERE run_id=?", (run,)))
    c.close()
    want = {(str(p.relative_to(src)), p.stat().st_size) for p in ingest.walk(src)}
    return str(Path(db_path).resolve()) if have == want else None


def mutate(src, out, types, k=10, seed=42, base_db=None):
    src, out = Path(src).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for p in ingest.walk(src):
        if p.suffix.lower() in (".pdf", ".xlsx", ".kmz") and p.stat().st_size <= MAX_SRC_BYTES:
            files.setdefault(ingest.role_of(p), p)
    ctx = {"c09": rule_params("C09"), "c33": rule_params("C33")}
    facts, mutants, skipped = {}, [], {}
    for t in types:
        role, expect = TYPES[t]
        p = files.get(role)
        if p is None:
            skipped[t] = "no source file"
            continue
        if p not in facts:
            facts[p] = facts_of(p)[1]
        rng = random.Random(f"{seed}:{t}")
        cands = candidates(t, facts[p])
        if t == "M9":   # each mention x each other standard speed
            cands = [(fn, dict(f, _speed=s)) for fn, f in cands for s in SPEEDS if s != int(float(f["value"]))]
        if t == "M10":
            cands = cands * k
        rng.shuffle(cands)
        made = fails = 0
        for fn, target in cands:
            if made >= k:
                break
            dst = out / f"{t}_{made + 1:02d}{p.suffix.lower()}"
            try:
                change, loc = fn(target, p, dst, rng, dict(ctx, speed=target.get("_speed")))
            except Skip:
                fails += 1
                dst.unlink(missing_ok=True)
                continue
            made += 1
            mutants.append({"id": dst.stem, "type": t, "role": role, "src_rel": str(p.relative_to(src)),
                            "path": str(dst), "sha256": ingest.sha256_file(dst), "change": change,
                            "loc": loc, "expect": expect})
        skipped[t] = fails
    manifest = {"src": str(src), "seed": seed, "k": k, "types": types, "base_db": base_db_for(src, base_db),
                "skipped_candidates": skipped, "mutants": mutants}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--types", default="M1-M13")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--base-db", default=str(ROOT / "private" / "runs" / "sample.db"),
                    help="full run of --src reused as the baseline when it matches (else mutation_score builds one)")
    a = ap.parse_args(argv)
    m = mutate(a.src, a.out, parse_types(a.types), a.k, a.seed, a.base_db)
    counts = {t: sum(x["type"] == t for x in m["mutants"]) for t in m["types"]}
    print(" ".join(f"{t}={n}" for t, n in counts.items()), f"mutants={len(m['mutants'])}",
          f"base_db_reused={int(bool(m['base_db']))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
