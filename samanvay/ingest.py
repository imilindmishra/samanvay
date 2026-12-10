"""Ingest: walk an input folder, hash files, detect each document's role from content, store document/page rows.

Role = keyword score on content (first 2 pages / sheet names / slide text) + page geometry
(A3-or-larger landscape with low text density → drawing roles); file name is a weak prior (≤ 20%).
"""
import hashlib, re, tomllib, zipfile
from pathlib import Path

import pymupdf

from samanvay import db

ROLES_TOML = Path(__file__).with_name("roles.toml")
EXT_KIND = {".pdf": "pdf", ".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "xlsx", ".pptx": "pptx", ".kmz": "kmz", ".kml": "kmz"}
_CFG = None


def cfg():
    global _CFG
    if _CFG is None:
        _CFG = tomllib.loads(ROLES_TOML.read_text())
    return _CFG


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


TITLE_MAX_DRAWINGS = 20   # a cover / divider sheet: a few frame lines around its title


def page_kind(text_chars, image_cover, drawings=None):
    """text | mixed | raster | title (short text, no image, a bare frame: nothing left unread) | vector-no-text."""
    if text_chars >= 100:
        return "mixed" if image_cover >= 0.5 else "text"
    if image_cover >= 0.5:
        return "raster"
    if text_chars >= 10 and drawings is not None and drawings <= TITLE_MAX_DRAWINGS:
        return "title"
    return "vector-no-text"


def drawing_count(page):
    try:
        return len(page.get_cdrawings())
    except Exception:
        return None


def image_cover(page):
    area = abs(page.rect)
    if not area:
        return 0.0
    cov = 0.0
    try:
        for info in page.get_image_info():
            r = pymupdf.Rect(info["bbox"]) & page.rect
            cov += abs(r)
    except Exception:
        return 0.0
    return min(1.0, cov / area)


# a page that opens with a schedule heading line ('SCHEDULE - A', 'Schedule-B', '(Schedule B-1)', '(Schedule-C)')
_SCHED_HEAD = re.compile(r"^\(?\s*schedule\s*[-–—:]?\s*([a-r])(?:\s*[-–—]?\s*\d{1,2})?\s*\)?\s*$", re.I)
SCHED_HEAD_LINES = 10  # running headers come first; body text further down only cites schedules
SCHEDULE_ROLES = {k: f"SCHEDULE_{k}" for k in "ABCD"}


def schedule_heading(text):
    """Letter of a schedule heading line near the top of a page, else None."""
    for ln in [ln.strip() for ln in text.splitlines() if ln.strip()][:SCHED_HEAD_LINES]:
        m = _SCHED_HEAD.match(ln)
        if m:
            return m.group(1).upper()
    return None


def schedule_sections(pages):
    """{role: [0-based page indexes]} when one PDF holds two or more of Schedules A-D (each page belongs to the last
    schedule heading above it); None for a single-schedule file, so it keeps its one document role."""
    sec = {}
    for p in pages:
        r = SCHEDULE_ROLES.get(p.get("sched"))
        if r:
            sec.setdefault(r, []).append(p["no"] - 1)
    return sec if len(sec) >= 2 else None


_HEAD = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,2})\.?\s+([A-Z][A-Za-z ,&/()-]{3,80})\s*$", re.M)


def pdf_pages(doc):
    """Per-page stats + section map (TOC, fallback numbered heading carried forward)."""
    toc = {}
    try:
        for lvl, title, pno in doc.get_toc():
            if pno >= 1:
                toc.setdefault(pno, title.strip()[:120])
    except Exception:
        pass
    out, section, sched = [], None, None
    for i, page in enumerate(doc):
        try:
            text = page.get_text()
        except Exception:
            text = ""
        n = len(text.strip())
        if i + 1 in toc:
            section = toc[i + 1]
        elif not toc:
            m = _HEAD.search(text[:600])
            if m:
                section = f"{m.group(1)} {m.group(2).strip()}"
        sched = schedule_heading(text) or sched
        out.append({"no": i + 1, "w": page.rect.width, "h": page.rect.height, "text_chars": n,
                    "kind": page_kind(n, cov := image_cover(page) if n < 100 or i < 3 else 0.0,
                                      drawing_count(page) if 10 <= n < 100 and cov < 0.5 else None),
                    "section": section, "sched": sched, "text": text if i < 2 else None})
    return out


def is_drawing_geometry(pages):
    """A3-or-larger, landscape, low text density on most pages."""
    if not pages:
        return False
    big = sum(1 for p in pages if max(p["w"], p["h"]) >= 1100 and p["w"] > p["h"])
    return big / len(pages) >= 0.5


def _xlsx_text(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True)
    names = list(wb.sheetnames)
    wb.close()
    return " ; ".join(names), len(names)


_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
PPTX_COVER = 0.9   # a text shape this much covered by one picture above it is not visible


def _slide_parts(z):
    """Slide part names in presentation order (slide file order without presentation.xml)."""
    from xml.etree import ElementTree as ET
    names = z.namelist()
    if "ppt/presentation.xml" in names and "ppt/_rels/presentation.xml.rels" in names:
        target = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))}
        return ["ppt/" + target[s.get(_R + "id")].lstrip("/").removeprefix("ppt/")
                for s in ET.fromstring(z.read("ppt/presentation.xml")).iter(_P + "sldId")]
    return sorted((n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                  key=lambda n: int(re.findall(r"\d+", n)[0]))


def pptx_slides(z):
    """[(slide_no, slide XML root)] of an open PPTX zip in presentation order. The one slide reader: every PPTX
    text reader takes its text from pptx_shapes(root, pptx_palette(z, slide_no))."""
    from xml.etree import ElementTree as ET
    slides = [(no, ET.fromstring(z.read(n))) for no, n in enumerate(_slide_parts(z), 1)]
    return [(no, root) for no, root in slides if root.get("show") not in ("0", "false")]   # hidden slides are not shown: not read


def _xfrm(el):
    for path in (f"{_P}spPr/{_A}xfrm", f"{_P}xfrm", f"{_P}grpSpPr/{_A}xfrm"):
        x = el.find(path)
        if x is not None:
            return x
    return None


def _pair(x, tag, a, b):
    e = x.find(_A + tag)
    return (int(e.get(a, 0)), int(e.get(b, 0))) if e is not None else None


def _area(b):
    return max(0, b[2] - b[0]) * max(0, b[3] - b[1])


def _xml(z, part):
    from xml.etree import ElementTree as ET
    try:
        return ET.fromstring(z.read(part)) if part else None
    except (KeyError, ET.ParseError):
        return None


def _rel(z, part, kind):
    """Part name of the first internal relationship of `part` whose type ends in /kind, else None."""
    import posixpath
    d, f = posixpath.split(part or "")
    rels = _xml(z, f"{d}/_rels/{f}.rels") if part else None
    for r in rels if rels is not None else []:
        if (r.get("Type") or "").endswith("/" + kind) and r.get("TargetMode") != "External":
            t = r.get("Target") or ""
            return t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join(d, t))
    return None


def pptx_palette(z, no):
    """How slide `no` resolves colours, from its own layout, master and theme:
    map: colour map (bg1 -> lt1 ...): the master's p:clrMap, replaced by the layout's then the slide's
         p:clrMapOvr/a:overrideClrMapping (a:masterClrMapping: inherit the map so far); None when the slide -> layout -> master
         chain or the master's map cannot be read (bg/tx colours are then unknown);
    theme: {slot: RRGGBB} of the master's theme ({}: scheme colours are not compared with hex ones);
    fills / bgfills: the theme's fillStyleLst / bgFillStyleLst entries (for p:style fillRef idx)."""
    out = {"map": None, "theme": {}, "fills": [], "bgfills": []}
    parts = _slide_parts(z)
    if not 1 <= no <= len(parts):
        return out
    slide = parts[no - 1]
    layout = _rel(z, slide, "slideLayout")
    master = _rel(z, layout, "slideMaster")
    m = _xml(z, master)
    cm = m.find(_P + "clrMap") if m is not None else None
    if cm is not None:
        mp = dict(cm.attrib)
        for part in (layout, slide):
            x = _xml(z, part)
            ovr = x.find(_P + "clrMapOvr") if x is not None else None
            # a:masterClrMapping (written on nearly every slide) means "inherit": keep the map built so far
            if ovr is not None and ovr.find(_A + "overrideClrMapping") is not None:
                mp = dict(ovr.find(_A + "overrideClrMapping").attrib)
        out["map"] = mp
    t = _xml(z, _rel(z, master, "theme"))
    if t is not None:
        for cs in t.iter(_A + "clrScheme"):
            for el in cs:
                c, sysc = el.find(_A + "srgbClr"), el.find(_A + "sysClr")
                c = c.get("val") if c is not None else sysc.get("lastClr") if sysc is not None else None
                if c:
                    out["theme"][el.tag.rsplit("}", 1)[-1]] = c.upper()
            break
        for key, tag in (("fills", "fillStyleLst"), ("bgfills", "bgFillStyleLst")):
            lst = next(t.iter(_A + tag), None)
            out[key] = list(lst) if lst is not None else []
    return out


MAPPED = ("bg1", "tx1", "bg2", "tx2")   # scheme names that go through the colour map


def _colour(fill, pal):
    """Comparable key of an a:solidFill (or fontRef / fillRef) colour, None when it cannot be told. Modifiers
    (lumMod, shade, tint, alpha ...) are part of the key: equal only when both carry the same ones."""
    if fill is None:
        return None
    for c in fill:
        tag, mods = c.tag.rsplit("}", 1)[-1], tuple((m.tag.rsplit("}", 1)[-1], m.get("val")) for m in c)
        if tag == "srgbClr":
            return ("x", (c.get("val") or "").upper(), mods)
        if tag == "sysClr" and c.get("lastClr"):
            return ("x", c.get("lastClr").upper(), mods)
        if tag == "schemeClr" and c.get("val") != "phClr":
            name = c.get("val")
            if name in MAPPED:
                name = (pal["map"] or {}).get(name)
                if name is None:
                    return None
            return ("x", pal["theme"][name], mods) if name in pal["theme"] else ("s", name, mods)
        if tag == "prstClr":
            return ("p", c.get("val"), mods)
        return None
    return None


def _ref_fill(ref, pal):
    """A p:style fillRef as a fill: None (idx 0, no fill), the ref itself when the theme's fill style entry is a plain
    solid fill of the ref colour, else 'unknown' (gradient / pattern / picture / unresolvable)."""
    try:
        idx = int(ref.get("idx", 0))
    except ValueError:
        return "unknown"
    if idx == 0:
        return None
    lst, i = (pal["bgfills"], idx - 1001) if idx >= 1001 else (pal["fills"], idx - 1)
    e = lst[i] if 0 <= i < len(lst) else None
    if e is None or e.tag != _A + "solidFill" or len(e) != 1:
        return "unknown"
    c = e[0]
    return ref if c.tag == _A + "schemeClr" and c.get("val") == "phClr" and not len(c) else "unknown"


FILLS = ("solidFill", "noFill", "gradFill", "blipFill", "pattFill", "grpFill")


def _own_fill(props):
    """'unknown' when props set a fill that is not solid, the solidFill element, or None when no fill is set."""
    for f in FILLS:
        e = props.find(_A + f) if props is not None else None
        if e is not None:
            return e if f == "solidFill" else "unknown"
    return None


def _drop_same_colour_runs(sp, pal):
    """Remove runs whose colour equals the shape's own solid fill (text drawn in the fill colour cannot be seen).
    True when no visible text is left. Colour: run rPr, else paragraph / list-style default, else p:style fontRef;
    fill: spPr, else p:style fillRef (_ref_fill). Anything not solid or not resolvable keeps the text."""
    style = sp.find(_P + "style")
    fill = _own_fill(sp.find(_P + "spPr"))
    if fill is None and style is not None and style.find(_A + "fillRef") is not None:
        fill = _ref_fill(style.find(_A + "fillRef"), pal)
    bg = None if isinstance(fill, str) else _colour(fill, pal)
    if bg is None:
        return False
    font = style.find(_A + "fontRef") if style is not None else None
    placeholder = sp.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph") is not None   # its colours come from the layout
    lst = sp.find(f"{_P}txBody/{_A}lstStyle")
    seen = left = 0
    for p in sp.iter(_A + "p"):
        ppr = p.find(_A + "pPr")
        lvl = int(ppr.get("lvl", 0)) if ppr is not None else 0
        dflt = _own_fill(ppr.find(_A + "defRPr") if ppr is not None else None)
        if dflt is None and lst is not None:
            dflt = _own_fill(lst.find(f"{_A}lvl{lvl + 1}pPr/{_A}defRPr"))
        for r in list(p.findall(_A + "r")):
            if not "".join(t.text or "" for t in r.iter(_A + "t")).strip():
                continue
            seen += 1
            own = _own_fill(r.find(_A + "rPr"))
            c = own if own is not None else dflt if dflt is not None else (None if placeholder else font)
            if not isinstance(c, str) and _colour(c, pal) == bg:
                p.remove(r)
            else:
                left += 1
    return bool(seen) and not left


def pptx_shapes(root, palette=None):
    """Visible text shapes of a slide in z-order: [(p:sp or p:graphicFrame element, bbox in points or None)].
    Not visible, so skipped: a shape marked hidden (its own or an enclosing group's cNvPr hidden="1"), a text shape
    whose frame is >= PPTX_COVER covered by one picture later in z-order (template text under a pasted image; a
    semi-transparent picture counts as covering), and
    text drawn in the shape's own fill colour (runs removed from the element; palette = pptx_palette(z, slide_no);
    without it bg/tx scheme colours are unknown and such text is kept). Group transforms (off/ext vs chOff/chExt) map child frames to slide coordinates; of an
    mc:AlternateContent the first Choice is read."""
    items = []   # (tag, element, bbox in EMU)

    def walk(parent, tf):
        for el in parent:
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "AlternateContent":   # mc:AlternateContent: the first mc:Choice, else mc:Fallback (never both)
                alt = el.find(_MC + "Choice")
                alt = alt if alt is not None else el.find(_MC + "Fallback")
                if alt is not None:
                    walk(alt, tf)
                continue
            if tag not in ("sp", "pic", "graphicFrame", "grpSp", "cxnSp"):
                continue
            nv = el.find(f"./*/{_P}cNvPr")
            if nv is not None and nv.get("hidden") in ("1", "true"):
                continue
            x = _xfrm(el)
            off, ext = (_pair(x, "off", "x", "y"), _pair(x, "ext", "cx", "cy")) if x is not None else (None, None)
            box = None
            if off and ext:
                (x0, y0), (x1, y1) = tf(*off), tf(off[0] + ext[0], off[1] + ext[1])
                box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            if tag == "grpSp":
                ch, chx = (_pair(x, "chOff", "x", "y"), _pair(x, "chExt", "cx", "cy")) if x is not None else (None, None)
                if off and ext and ch and chx and chx[0] and chx[1]:
                    sx, sy = ext[0] / chx[0], ext[1] / chx[1]
                    walk(el, lambda px, py, tf=tf: tf(off[0] + (px - ch[0]) * sx, off[1] + (py - ch[1]) * sy))
                else:
                    walk(el, tf)
            else:
                items.append((tag, el, box))
    tree = root.find(f"{_P}cSld/{_P}spTree")
    walk(tree if tree is not None else [], lambda px, py: (px, py))
    out = []
    for i, (tag, el, box) in enumerate(items):
        if tag not in ("sp", "graphicFrame"):
            continue
        if box and _area(box) and any(t == "pic" and b and _area((max(box[0], b[0]), max(box[1], b[1]),
                                                                  min(box[2], b[2]), min(box[3], b[3])))
                                      >= PPTX_COVER * _area(box) for t, _, b in items[i + 1:]):
            continue
        if tag == "sp" and _drop_same_colour_runs(el, palette or {"map": None, "theme": {}, "fills": [], "bgfills": []}):
            continue
        out.append((el, [round(v / 12700, 1) for v in box] if box else None))
    return out


def pptx_hidden_lines(root, palette=None):
    """Text of a slide that pptx_shapes does not show (hidden shapes, text under a picture, text in its own fill
    colour), one entry per paragraph. Not used as project data; kept so a check for text left over from another
    project (C29) still sees it. Call before pptx_shapes on the same root (that removes same-colour runs)."""
    from collections import Counter

    def paras(el):
        for ch in el:
            if ch.tag == _MC + "Fallback":   # read once: the Choice of an mc:AlternateContent
                continue
            if ch.tag == _A + "p":
                yield "".join(t.text or "" for t in ch.iter(_A + "t"))
            else:
                yield from paras(ch)
    tree = root.find(f"{_P}cSld/{_P}spTree")
    every = Counter(t for t in paras(tree if tree is not None else []) if t.strip())
    shown = Counter(t for sh, _ in pptx_shapes(root, palette) for t in pptx_text(sh) if t.strip())
    return list((every - shown).elements())


def pptx_text(shape):
    """Paragraph texts of a visible shape (runs joined)."""
    return ["".join(t.text or "" for t in p.iter(_A + "t")) for p in shape.iter(_A + "p")]


def _pptx_text(path):
    with zipfile.ZipFile(path) as z:
        slides = pptx_slides(z)
        t = " ".join(ln for no, root in slides[:3] for sh, _ in pptx_shapes(root, pptx_palette(z, no))
                     for ln in pptx_text(sh))
        n = sum(1 for x in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", x))   # hidden slides count too
    return t, n


def score_roles(kind, text, name, drawing):
    c = cfg()
    cap = c["settings"]["cap_per_pattern"]
    wname = c["settings"]["name_weight"]
    text, name = (text or "").lower(), name.lower()
    scores = {}
    for role, spec in c["roles"].items():
        rk = spec["kind"]
        if kind == "pdf":
            if rk not in ("pdf", "drawing"):
                continue
            if (rk == "drawing") != drawing:
                continue
        elif rk != kind:
            continue
        s = sum(min(cap, len(re.findall(p, text))) for p in spec["text"])
        s += c["settings"].get("title_points", 3) * sum(1 for p in spec.get("title", []) if re.search(p, text[:600]))
        n = sum(1 for p in spec.get("name", []) if re.search(p, name))
        total = s + (wname / (1 - wname)) * max(s, 1) * min(n, 1) if s else 0.5 * min(n, 1)
        scores[role] = total
    return scores


TITLE_OCR_PAGES = 3   # evenly spaced sheets whose title block is OCRed when a drawing volume has no usable text


def title_block_text(path, n=TITLE_OCR_PAGES):
    """OCR of the bottom-right title block of n evenly spaced sheets (CAD text exported as outlines); '' without
    the local OCR engine. ~1.5 s per sheet."""
    from samanvay.extract import drawing as D
    eng = D.ocr_engine()
    if eng is None:
        return ""
    import numpy as np
    out = []
    with pymupdf.open(path) as doc:
        for i in sorted({k * doc.page_count // n for k in range(n)}):
            r = doc[i].rect
            pix = doc[i].get_pixmap(dpi=150, clip=pymupdf.Rect(r.x0 + r.width * 2 / 3, r.y0 + r.height * 2 / 3, r.x1, r.y1),
                                    colorspace=pymupdf.csRGB, alpha=False)
            res, _ = eng(np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3))
            out += [x[1] for x in res or ()]
    return " ".join(out)


PASSWORD, DAMAGED, SCAN = "password-protected", "file is damaged", "no text layer (scan)"
_OLE = b"\xd0\xcf\x11\xe0"   # an encrypted .xlsx / .pptx is an OLE container, as is an old binary .xls


def _bad_reason(path):
    """Plain reason a document of a known type could not be opened."""
    with open(path, "rb") as f:
        ole = f.read(4) == _OLE
    if ole:
        return "old .xls format: save it as .xlsx" if path.suffix.lower() == ".xls" else PASSWORD
    return DAMAGED


def detect(path):
    """Returns dict(role, score, kind, pages(list of page dicts or count), scores, reason). reason (None when the
    document was read): PASSWORD, DAMAGED, SCAN (every page a raster image: C41 lists the pages) or another plain
    sentence; an unreadable file keeps role UNKNOWN and no pages."""
    path = Path(path)
    kind = EXT_KIND.get(path.suffix.lower())
    if kind is None:
        return {"role": "UNKNOWN", "score": 0.0, "kind": "other", "pages": [], "n_pages": 0, "scores": {}, "reason": None}
    pages, text, n_pages, drawing = [], "", 0, False
    try:
        if kind == "pdf":
            with pymupdf.open(path) as doc:
                if doc.needs_pass:
                    return {"role": "UNKNOWN", "score": 0.0, "kind": kind, "pages": [], "n_pages": 0, "scores": {},
                            "error": True, "reason": PASSWORD}
                pages = pdf_pages(doc)
            if not pages:
                raise ValueError("no pages")
            n_pages = len(pages)
            text = " ".join(p["text"] or "" for p in pages[:2])
            drawing = is_drawing_geometry(pages)
        elif kind == "xlsx":
            text, n_pages = _xlsx_text(path)
        elif kind == "pptx":
            text, n_pages = _pptx_text(path)
        elif kind == "kmz":
            text, n_pages = "kml", 1
    except Exception:
        try:
            reason = _bad_reason(path)
        except OSError:
            reason = DAMAGED
        return {"role": "UNKNOWN", "score": 0.0, "kind": kind, "pages": [], "n_pages": 0, "scores": {}, "error": True,
                "reason": reason}
    for p in pages:
        p.pop("text", None)
    scores = score_roles(kind, text, path.name, drawing)
    if drawing and max(scores.values(), default=0) <= 0:  # no title in the text layer: read the title blocks
        try:
            scores = score_roles(kind, title_block_text(path), path.name, drawing)
        except Exception:
            pass
    if not scores or max(scores.values()) <= 0:
        role, sc = "UNKNOWN", 0.0
    else:
        role, sc = max(scores.items(), key=lambda kv: kv[1])
    sections = None if drawing else schedule_sections(pages)
    if sections and role == "UNKNOWN":  # cover and index pages first: the schedule headings decide
        role, sc = next(iter(sections)), float(len(sections))
    for p in pages:  # page role: its schedule in a combined schedules PDF (None outside A-D), else the document role
        sched = p.pop("sched", None)
        p["role"] = SCHEDULE_ROLES.get(sched) if sections else role
    scan = bool(pages) and all(p["kind"] == "raster" for p in pages)
    return {"role": role, "score": sc, "kind": "drawing" if drawing else kind, "pages": pages,
            "n_pages": n_pages, "scores": scores, "sections": sections, "reason": SCAN if scan else None}


def walk(input_dir):
    return [p for p in sorted(Path(input_dir).rglob("*")) if p.is_file() and not p.name.startswith((".", "~$"))]


def ingest(c, input_dir, run_id=None):
    """Store document + page rows; returns list of (doc_id, path, role)."""
    out = []
    root = Path(input_dir)
    for p in walk(root):
        info = detect(p)
        doc_id = db.insert_document(c, run_id=run_id, sha256=sha256_file(p), rel_path=str(p.relative_to(root)),
                                    role=info["role"], role_score=round(info["score"], 3), kind=info["kind"],
                                    pages=info["n_pages"], bytes=p.stat().st_size)
        for pg in info["pages"]:
            db.insert_page(c, doc_id=doc_id, no=pg["no"], w=pg["w"], h=pg["h"], text_chars=pg["text_chars"],
                           kind=pg["kind"], section=pg["section"], role=pg["role"])
        out.append((doc_id, p, info["role"]))
    c.commit()
    return out


ROLE_CACHE = Path(__file__).resolve().parent.parent / "private" / ".role_cache.json"


def role_of(path):
    """Detected role, cached by path/size/mtime (probes call this repeatedly on large files)."""
    import json
    p = Path(path)
    st = p.stat()
    key = f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}"
    cache = {}
    if ROLE_CACHE.exists():
        try:
            cache = json.loads(ROLE_CACHE.read_text())
        except Exception:
            cache = {}
    if key not in cache:
        cache[key] = detect(p)["role"]
        try:
            ROLE_CACHE.parent.mkdir(parents=True, exist_ok=True)
            ROLE_CACHE.write_text(json.dumps(cache))
        except OSError:
            pass
    return cache[key]


def files_with_role(input_dir, role):
    return [p for p in walk(input_dir) if role is None or role_of(p) == role]
