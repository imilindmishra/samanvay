"""Report and PPT parameter extractor (T-15): package-level parameters and cited codes, every mention kept.

PDF (main / pavement / traffic report): PyMuPDF words grouped into visual lines by baseline (so a table row
"Design Speed | 80 km/h" reads as one line); each fact gets page + bbox (union of the matched words).
PPTX (PATSC deck): zipfile + XML, slides in presentation order; a paragraph or a table row (cells joined by
" | ") is a line; page = slide number, bbox = the shape's frame in points.
Hidden slide text (hidden shapes, text under a picture) is not read (ingest.pptx_shapes).
Cost break-up: a line / table row naming one cost component (params.toml [components]) and ending in one amount
becomes cost_component.amount (value as printed, unit INR / INR lakh / INR Cr). A cost header ('Amount (Rs. Cr.)')
gives the unit of bare figures below it on that page / slide. When a component row wraps over PDF lines, the page's
ruled tables are read too (PyMuPDF find_tables, cells joined by " | ") and every pattern runs on their rows.
Patterns live in samanvay/params.toml. A param value whose nearest preceding qualifier on the line is 'existing'
(not proposed/new/design/to) describes the existing road and is skipped.
"""
import argparse, re, sys, tomllib, zipfile
from pathlib import Path

import pymupdf

from samanvay import db
from samanvay.ingest import pptx_hidden_lines, pptx_palette, pptx_shapes, pptx_slides, pptx_text

SCHEDULE_PARAMS = {"design_speed_kmph"}  # schedules state msa / design period as minimums: not compared as values;  # also read from the schedules (sentence text: values wrap lines)
SCHEDULES = {"SCHEDULE_B", "SCHEDULE_D"}
ROLES = {"MAIN_REPORT", "PAVEMENT_REPORT", "TRAFFIC_REPORT", "PATSC_PPT"} | SCHEDULES
EXTRACTOR = "params"
TOML = Path(__file__).resolve().parent.parent / "params.toml"

FACTS = {
    "slide.hidden_text": "a paragraph of a slide that is not shown (hidden, under a picture, same colour as its fill); "
                         "never project data, read only by C29 (text left over from another project)",
    "param.design_speed_kmph": "design speed, km/h (a range '80-100' gives its first value; text has the line)",
    "param.lanes": "number of lanes of the proposed highway ('2-Lane to 4-Lane' gives 4)",
    "param.project_length_km": "project / design length, km",
    "param.row_width_m": "right of way, m (lines saying 'existing right of way' are skipped)",
    "param.carriageway_width_m": "carriageway width per direction, m ('2 x 7.0 m' gives 7.0)",
    "param.paved_shoulder_m": "paved shoulder width, m",
    "param.earthen_shoulder_m": "earthen shoulder width, m",
    "param.median_m": "median width, m",
    "param.design_msa": "design traffic, million standard axles (every 'n msa' mention)",
    "param.design_cbr_pct": "design / effective subgrade CBR, %",
    "param.growth_rate_pct": "traffic growth rate, %",
    "param.vdf": "vehicle damage factor (average)",
    "param.ldf": "lane distribution factor",
    "param.design_period_years": "pavement design period, years",
    "param.aadt_veh": "average daily traffic, vehicles/day",
    "param.aadt_pcu": "traffic in PCU/day",
    "param.tpc_cr": "total project cost, INR crore",
    "param.civil_cost_cr": "civil cost, INR crore",
    "param.gst_pct": "GST rate, %",
    "param.cvpd": "commercial vehicles per day",
    "cost_component.amount": "cost break-up line amount as printed (value), unit INR / INR lakh / INR Cr; key_struct = "
                             "component name (params.toml [components]); text = the line or table row",
    "param.crust_bc_mm": "BC layer thickness, mm (table rows 'BC ... 40')",
    "param.crust_dbm_mm": "DBM layer thickness, mm",
    "param.crust_wmm_mm": "WMM (incl. reinforced WMM) layer thickness, mm",
    "param.crust_gsb_mm": "GSB layer thickness, mm",
    "param.crust_subgrade_mm": "subgrade thickness, mm",
    "code_ref.edition": "cited code; key_struct = 'IRC:SP:84' / 'IRC:37' / 'IS:456' / 'MORTH'; value = edition year "
                        "(MoRTH: revision number) or NULL when none is printed",
}
WORDS = {"two": 2, "four": 4, "six": 6, "eight": 8}
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_PATS = None


def patterns():
    global _PATS
    if _PATS is None:
        cfg = tomllib.loads(TOML.read_text())
        pats = []
        for p in cfg["param"]:
            rx = p["regex"].replace("{W}", r"[^\d\n]{0,%d}?" % p.get("window", 40))
            pats.append((p["name"], re.compile(rx, re.I), p.get("unit", ""), p.get("kind", "num")))
        comps = {k: [re.compile(x, re.I) for x in v] for k, v in cfg["components"].items()}
        _PATS = pats, re.compile(cfg["codes"]["irc"]), re.compile(cfg["codes"]["morth"], re.I), comps
    return _PATS


def value(m, kind):
    raw = m.group(1).replace(",", "").lower()
    if kind == "words":
        return WORDS.get(raw) or int(raw)
    v = float(raw)
    if kind == "cr":
        u = m.groupdict().get("u")
        v = (v / 100 if u.lower().startswith("la") else v) if u else (v / 1e7 if v >= 1e5 else v)
        return round(v, 4)
    return int(v) if v.is_integer() else v


QUALIFIER = re.compile(r"(?i)\b(existing|proposed|new|design|to|into)\b")


def _existing(text, pos):
    """Is the value at pos about the existing road? (last qualifier before it is 'existing': 'Existing Carriageway
    02 lane' yes; 'Existing 2-Lane to 4-Lane' no, 'to' re-qualifies)."""
    q = [m.group(1).lower() for m in QUALIFIER.finditer(text, 0, pos)]
    return bool(q) and q[-1] == "existing"


def match_line(text):
    """[(entity, attribute, value, unit, (start, end))] for one line; every mention kept, one fact per span."""
    pats, irc, morth, _ = patterns()
    out, seen = [], set()
    for name, rx, unit, kind in pats:
        for m in rx.finditer(text):
            if (name, m.start(1)) in seen or _existing(text, m.start(1)):
                continue
            seen.add((name, m.start(1)))
            try:
                out.append(("param", name, value(m, kind), unit, m.span()))
            except ValueError:
                continue
    for m in irc.finditer(text):
        code = f"{m.group(1)}:{'SP:' if m.group(2) else ''}{m.group(3)}"
        out.append(("code_ref", code, int(m.group(4)) if m.group(4) else None, "", m.span()))
    for m in morth.finditer(text):
        rev = m.group(1) or {"fourth": "4", "fifth": "5", "sixth": "6"}[m.group(2).lower()]
        out.append(("code_ref", "MORTH", int(rev), "", m.span()))
    return out


NOT_COMPONENT = re.compile(r"(?i)\btotal\b|\bsum\b|@|%|\+|\bper\b|\bno\.?\s*of\b|\bnumber\b"   # totals, rates, counts
                           r"|\b(?:each|one|single|unit)\b"                                       # unit costs
                           r"|\b(?:gst|tax|cess|contingenc(?:y|ies)|supervision|escalation|centages?)\b[^|]{0,25}?\bon\b"
                           r"|maintenance|\bo\s*&\s*m\b|\boperations?\b|\broutine\b|\bperiodic\b|\brenewals?\b")  # not capital


def component_of(label):
    """Normalised cost component a label names (params.toml [components]); None for none, two or more (ambiguous),
    or a total / percentage / rate line."""
    if not label or NOT_COMPONENT.search(label):
        return None
    hit = {k for k, rxs in patterns()[3].items() if any(rx.search(label) for rx in rxs)}
    return hit.pop() if len(hit) == 1 else None


# A cost header sets the money unit of the rows directly under it: 'Amount (Rs. Cr.)', 'Cost (In Crores)' -> cr,
# 'Amount in Lakhs', 'Cost (Rs in lakh)' -> lakh, 'Amount (Rs.)' -> rs, a title line 'Abstract of (Civil) Cost' -> ''
# (money, unit unknown). It ends at a blank line, a heading, a total row, or the header row of another table.
MONEY_HEAD = re.compile(r"(?i)\b(?:amount|cost)s?\b[^|\d]{0,20}?(?:\(\s*)?(?:in\s+)?(?:(?:rs\.?|inr|₹)\s*)?(?:in\s+)?"
                        r"(cr(?:ores?)?|lakhs?|lacs?|rs|inr|₹)(?![a-z])|^\W*abstract\s+of\s+(?:\w+\s+){0,2}costs?\W*$")
HEADING = re.compile(r"(?i)^\s*(?:table|figure|fig\.|chapter|section|annex(?:ure)?)\s*[-\d.A-Z]*\b"
                     r"|^\s*\d{1,2}(?:\.\d{1,2})*\.?\s+[A-Za-z][^|\d]*$")
COST_LINE = re.compile(r"(?i)^(?P<label>.*?)[\s|:=-]*(?P<rs>rs\.?|₹|inr)?\s*(?P<amt>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
                       r"\s*(?P<u>cr(?:ores?)?|lakhs?|lacs?)?\.?[\s|]*$")
SERIAL = re.compile(r"(?i)^\W*(?:\(?(?:\d{1,3}[a-z]?|[ivx]{1,5}|[a-z])[.)]?)?[\s|]+")
LOOSE_NUM = re.compile(r"(?<![\w.,])\d[\d,]*(?:\.\d+)?(?![\w])")


# a rate, not an amount: 'Unit Cost (Rs. Cr/km)', 'Cost per km (Rs. Cr.)', 'Rate'
RATE = re.compile(r"(?i)\bper\s*(?:km|kilomet|m\b|met(?:er|re)|rm|sqm|sq\.?\s*m|cum|unit|no\b|each)|/\s*(?:km|r?m|sqm|cum|unit|no)\b"
                  r"|\bunit\s+(?:cost|rate)|\brates?\b")
# a row label measuring something other than money: 'Length of service road (km)', 'Land Acquisition (ha)'
MEASURE = re.compile(r"(?i)\b(?:kms?|m|mtrs?|r?mt?|met(?:er|re)s?|ha|hectares?|acres?|nos|sqm|sq\.?\s*m|cum|cu\.?\s*m|mm"
                     r"|width|length|area)\b")
LABEL_UNIT = re.compile(r"(?i)\b(cr(?:ores?)?|lakhs?|lacs?)\b")


def header_unit(text):
    """Money unit a cost header line sets ('cr' / 'lakh' / 'rs' / '' unknown), None when it is not one (a sentence,
    or a rate header such as 'Cost per km (Rs. Cr.)')."""
    t = text.strip()
    m = MONEY_HEAD.search(t)
    if not m or t[-1:].isdigit() or (" | " not in t and len(t.split()) > 12) or RATE.search(t):
        return None
    u = (m.group(1) or "").lower()
    return "cr" if u.startswith("cr") else "lakh" if u.startswith("la") else "rs" if u else ""


def money_context(text, ctx):
    """Money unit for the next line ('cr' / 'lakh' / 'rs' / '' unknown unit / None: not under a cost header)."""
    t = text.strip()
    h = header_unit(t)
    if h is not None:
        return h
    if (not t or HEADING.match(t) or (" | " in t and not re.search(r"\d", t))
            or (RATE.search(t) and (MONEY_HEAD.search(t) or not re.search(r"\d", t)))         # a rate table header
            or (COST_LINE.match(t) and re.search(r"(?i)\btotal\b", t))                        # a total closes the block
            or (t.endswith(".") and len(t.split()) >= 6 and not COST_LINE.match(t))):   # blank, heading, other table, prose
        return None
    return ctx


def match_cost(text, ctx):
    """[(cost_component, value as printed, unit, span)] for a cost break-up line ending in one amount. Without Rs / Cr
    / lakh on the line, only under a cost header (ctx not None) and with no other number in the label. Unit: Cr / lakh
    after the figure; else the header's crore / lakh for a figure under 1,00,000; else rupees for a figure of
    1,00,000 or more with Rs on the line or in the header; else unknown: not read. A crore / lakh unit in the row
    label ('Bus Bays (Rs in Lakhs)') overrides the header's; two different units on the row: not read. A label that
    measures something else (km, m, ha, nos, width, length, area ...) is not an amount."""
    m = COST_LINE.match(text)
    if not m:
        return []
    label = SERIAL.sub("", m.group("label"), count=1)
    if MEASURE.search(label):
        return []
    lu = {x.lower()[:2] for x in LABEL_UNIT.findall(label)}            # 'cr' / 'la'
    explicit = m.group("rs") or m.group("u") or lu
    if not explicit and (ctx is None or LOOSE_NUM.search(label)):
        return []
    comp = component_of(label)
    if comp is None:
        return []
    raw = m.group("amt").replace(",", "")
    u = (m.group("u") or "").lower()
    if len(lu) > 1 or (lu and u and u[:2] not in lu):                  # row units disagree: cannot tell
        return []
    if lu and not u:
        u = "cr" if "cr" in lu else "lakh"
    v = float(raw)
    if u and v >= 1e5:                                                  # crore / lakh on a rupee-sized figure
        return []
    if u:
        unit = "cr" if u.startswith("cr") else "lakh"
    elif ctx in ("cr", "lakh") and v < 1e5:
        unit = ctx
    elif v >= 1e5 and (m.group("rs") or ctx == "rs"):
        unit = "rs"
    else:
        return []
    return [("cost_component", comp, raw, {"cr": "INR Cr", "lakh": "INR lakh", "rs": "INR"}[unit],
             m.span("amt"))]


def wants_tables(text, ctx):
    """A line naming a cost component without its amount under a cost header: a wrapped table row."""
    return ctx is not None and not COST_LINE.match(text) and component_of(text) is not None


def table_rows(page):
    """[(text, bbox)] for the rows of ruled tables on a PDF page, cells joined with ' | ' ([] if the finder fails)."""
    out = []
    try:
        tabs = page.find_tables().tables
    except Exception:
        return []
    for tb in tabs:
        for row, cells in zip(tb.rows, tb.extract()):
            out.append((" | ".join(" ".join((x or "").split()) for x in cells), [round(v, 2) for v in row.bbox]))
        out.append(("", None))   # table end: its cost header ends here
    return out


def pdf_lines(page):
    """[(text, [(start, end, bbox)])]: words grouped into lines by vertical centre (3 pt tolerance)."""
    ws = sorted(page.get_text("words"), key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    groups, cur, cy = [], [], None
    for w in ws:
        y = (w[1] + w[3]) / 2
        if cur and abs(y - cy) > 3:
            groups.append(cur); cur = []
        if not cur:
            cy = y
        cur.append(w)
    if cur:
        groups.append(cur)
    out = []
    for g in groups:
        text, spans = "", []
        for w in sorted(g, key=lambda w: w[0]):
            if text:
                text += " "
            spans.append((len(text), len(text) + len(w[4]), tuple(w[:4])))
            text += w[4]
        out.append((text, spans))
    return out


def _union(spans, a, b):
    boxes = [bb for s, e, bb in spans if s < b and e > a]
    if not boxes:
        return None
    return [round(min(x[0] for x in boxes), 2), round(min(x[1] for x in boxes), 2),
            round(max(x[2] for x in boxes), 2), round(max(x[3] for x in boxes), 2)]


def pptx_lines(path, hidden=None):
    """Yield (slide_no, text, bbox) for paragraphs and table rows of visible shapes, slides in presentation order
    (hidden shapes, text under a picture and text in its own fill colour are not read: ingest.pptx_shapes).
    hidden: a list that receives (slide_no, text) of the text not shown (ingest.pptx_hidden_lines)."""
    with zipfile.ZipFile(path) as z:
        for no, root in pptx_slides(z):
            pal = pptx_palette(z, no)
            if hidden is not None:
                hidden += [(no, t) for t in pptx_hidden_lines(root, pal)]
            for shape, bbox in pptx_shapes(root, pal):
                if shape.tag == P + "graphicFrame":
                    for tr in shape.iter(A + "tr"):
                        yield no, " | ".join(" ".join(pptx_text(tc)).strip() for tc in tr.iter(A + "tc")), bbox
                else:
                    for t in pptx_text(shape):
                        yield no, t, bbox


def _sentence(text, a, b):
    """The sentence holding text[a:b], up to the end of the match (its qualifiers precede the value)."""
    start = max(text.rfind(". ", 0, a) + 2, text.rfind("(", 0, a) + 1 if text.rfind("(", 0, a) > a - 400 else 0, 0)
    return text[max(start, a - 200):b]


def extract(c, doc, path, pages=None):
    stats = {"pages": 0, "lines": 0, "mentions": 0, "code_refs": 0, "cost_lines": 0, "table_pages": 0, "not_read": 0}
    role = doc["role"] or "UNKNOWN"

    seen = set()

    def emit(page, text, bbox, hits):
        for entity, attr, val, unit, span in hits:
            if (attr, val, text, span) in seen:  # running headers/footers repeat the same line on every page
                continue
            seen.add((attr, val, text, span))
            if entity == "param":
                db.add_fact(c, doc["id"], "param", attr, val, page=page, bbox=bbox, extractor=EXTRACTOR, unit=unit,
                            text=text.strip()[:200], source_role=role)
                stats["mentions"] += 1
            elif entity == "cost_component":
                db.add_fact(c, doc["id"], "cost_component", "amount", val, page=page, bbox=bbox, extractor=EXTRACTOR,
                            unit=unit, struct=attr, text=text.strip()[:200], source_role=role)
                stats["cost_lines"] += 1
            else:
                db.add_fact(c, doc["id"], "code_ref", "edition", val, page=page, bbox=bbox, extractor=EXTRACTOR,
                            struct=attr, text=text.strip()[:200], source_role=role)
                stats["code_refs"] += 1
    try:
        if str(path).lower().endswith(".pptx"):
            slides, ctx, where, fresh, hidden = set(), None, None, False, []
            for no, text, bbox in pptx_lines(path, hidden):
                slides.add(no)
                stats["lines"] += 1
                if (no, bbox) != where:   # new shape: a cost header carries over only from a title just above
                    ctx = ctx if fresh and no == (where or (None,))[0] else None
                    where = (no, bbox)
                emit(no, text, bbox, match_line(text) + match_cost(text, ctx))
                fresh, ctx = header_unit(text) is not None, money_context(text, ctx)
            stats["pages"] = len(slides)
            for no, text in hidden:   # never project data; only the leftover-text check (C29) reads it
                db.add_fact(c, doc["id"], "slide", "hidden_text", text[:2000], page=no, extractor=EXTRACTOR,
                            text=text.strip()[:200], source_role=role)
                stats["hidden_lines"] = stats.get("hidden_lines", 0) + 1
        elif role in SCHEDULES:
            with pymupdf.open(path) as d:
                for i in (pages if pages is not None else range(len(d))):
                    stats["pages"] += 1
                    text = " ".join(d[i].get_text().split())
                    for h in match_line(text):
                        if h[1] in SCHEDULE_PARAMS:
                            emit(i + 1, _sentence(text, *h[4]), None, [h])
        else:
            with pymupdf.open(path) as d:
                for i, page in enumerate(d):
                    stats["pages"] += 1
                    ctx, wrapped, got = None, False, set()
                    for text, spans in pdf_lines(page):
                        stats["lines"] += 1
                        for h in match_line(text) + match_cost(text, ctx):
                            got.add((h[1], h[2]))
                            emit(i + 1, text, _union(spans, *h[4]), [h])
                        wrapped = wrapped or wants_tables(text, ctx)
                        ctx = money_context(text, ctx)
                    if wrapped:   # a cost row wraps over lines: read the page's table rows (cells joined) too
                        stats["table_pages"] += 1
                        tctx = None
                        for text, bbox in table_rows(page):
                            hits = [h for h in match_line(text) + match_cost(text, tctx) if (h[1], h[2]) not in got]
                            got |= {(h[1], h[2]) for h in hits}
                            emit(i + 1, text, bbox, hits)
                            tctx = money_context(text, tctx)
    except Exception:
        stats["not_read"] += 1
    c.commit()
    return stats


def main(argv=None):
    from samanvay.agg import fmt
    ap = argparse.ArgumentParser(prog="samanvay.extract.params")
    ap.add_argument("--pdf", required=True, help="report PDF or PPTX")
    ap.add_argument("--role", default="MAIN_REPORT")
    ap.add_argument("--summary", action="store_true")
    ns = ap.parse_args(argv)
    c = db.connect()
    did = db.insert_document(c, sha256="-", rel_path="input", role=ns.role)
    for k, v in extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), ns.pdf).items():
        print(f"{k}={fmt(v)}")
    if not ns.summary:
        for f in db.facts_for(c):
            print(f"{f['entity']}.{f['attribute']}={f['value']} page={f['page']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
