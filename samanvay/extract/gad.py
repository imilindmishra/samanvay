"""GAD reader (T-51): General Arrangement Drawings of structures -> `structure` facts (source_role = document role).

Sheet = a page whose text has 'GENERAL ARRANGEMENT' (or 'G.A.D') and a structure-type token. Text layer first;
a page whose text layer has no GAD title (CAD text exported as outlines, e.g. NH-515 D-4) is OCRed with the local
RapidOCR engine in 3x3 tiles (~20 s and ~450 MB RSS per A2 page; skipped when the engine is absent or ocr=False).
OCR is bounded per document by a page count (OCR_MAX_PAGES, in page order, no clock): later outlined pages are read
from the text layer only (ocr_skipped, reason 'page budget'; one gad_coverage.ocr_skipped fact per such page, so
C03-GAD does not call a structure's GAD missing when it may sit on an unread page). The output depends on the document
alone on one machine. Cross-machine caveat: RapidOCR 1.2.3 builds its own onnxruntime SessionOptions (no thread
argument), so the intra-op thread pool defaults to the machine's physical core count; onnxruntime 1.32 reads
ORT_INTRA_OP_NUM_THREADS / ORT_INTER_OP_NUM_THREADS from the environment when the options leave them unset, so a fixed
value must be exported before the engine is built (samanvay/extract/drawing.py ocr_engine, or the process environment).

Two-token rule (a value is VERIFIED only when two independent tokens on the sheet agree):
- type: GAD title vs another title occurrence / 'CL OF MNB' label / drawing-number code ('/MJB-02');
- chainage: title vs any other chainage token within 5 m (title block, 'CL OF .. CH.', elevation chainage row);
- span arrangement: notes/title arrangement vs dimension chain (n dims equal to the span, mm) or a second
  arrangement token; a support chain (dims between A1 P1 .. A2 labels) vs the same chain in another view;
- overall length / width / vertical clearance / skew / carriageway: labelled value vs a second labelled value or
  a bare dimension string of the same value (mm); overall length also vs the span sum.
Otherwise the fact is still written with agreement 0.0 / confidence 0.5 plus
structure.not_verifiable = '<attr>:<reason>' (single_token | tokens_disagree).
"""
import math, re, sys
from collections import Counter

import pymupdf

from samanvay import chainage
from samanvay.extract import drawing as D
from samanvay.extract.sch_b import FAMILY

ROLES = {"GAD"}
EXTRACTOR = "gad"

FACTS = {
    "structure.type": "MJB MNB VUP LVUP SVUP PUP VOP ROB RUB FLYOVER FOB BOX PIPE SLAB (same codes as Sch B)",
    "structure.type_family": "bridge | culvert | underpass | grade_separator | rail | footbridge",
    "structure.chainage_m": "design chainage from the GAD title, m (int); also key_chainage_m",
    "structure.span_arrangement": "normalised 'NxS' terms joined by '+', e.g. 3x30, 1x45.5+1x47.5+1x44.8",
    "structure.n_spans": "number of spans",
    "structure.span_m": "largest span, m; alone (no n_spans) when only 'c/c of exp. joint' / '27.0m SPAN' is printed",
    "structure.span_total_m": "sum of spans, m (computed)",
    "structure.overall_length_m": "stated overall / total length, m",
    "structure.width_m": "overall deck width, m",
    "structure.carriageway_m": "carriageway width per carriageway, m",
    "structure.vertical_clearance_m": "vertical clearance (underpasses; 3rd term of '(1 x 12.0 x 4.5)'), m",
    "structure.height_m": "box height (3rd term of the title arrangement for non-underpasses), m",
    "structure.skew_deg": "skew angle, degrees",
    "structure.not_verifiable": "'<attr>:<reason>' for every fact above that lacks a second agreeing token",
    "key": "key_struct = '<TYPE>@<chainage_m>' (same as Sch B), None when the sheet has no chainage (typical "
           "drawings); one sheet = one set of facts, so a 2-sheet GAD gives two sets with the same key",
}

TYPES = [(re.compile(p, re.I), k) for p, k in [
    (r"light\s*vehic\w*\s*under\s*pass|\bLVUP\b", "LVUP"), (r"small\s*vehic\w*\s*under\s*pass|\bSVUP\b", "SVUP"),
    (r"vehic\w*\s*under\s*pass|\bVUP\b", "VUP"), (r"vehic\w*\s*over\s*pass|\bVOP\b", "VOP"),
    (r"(?:pedestrian|cattle)\w*\s*under\s*pass|\b[PC]UP\b", "PUP"), (r"road\s*over\s*(?:bridge|rail)|\bROB\b", "ROB"),
    (r"road\s*under\s*(?:bridge|rail)|\bRUB\b", "RUB"), (r"fly\s*over", "FLYOVER"), (r"foot\s*over\s*bridge|\bFOB\b", "FOB"),
    (r"major\w*\s*bridge|\bMJB\b", "MJB"), (r"minor\w*\s*bridge|\bMNB\b", "MNB"), (r"box\s*culvert", "BOX"),
    (r"pipe\s*culvert", "PIPE"), (r"slab\s*culvert", "SLAB"),
    (r"\bs\s*h?\s*[iy]\s*h?\s*p\s*h\s*o\s*n", "SYPHON")]]   # syphon / siphon / shyphone (drawing spellings)
CODES = {"MJB": "MJB", "MNB": "MNB", "LVUP": "LVUP", "SVUP": "SVUP", "VUP": "VUP", "PUP": "PUP", "CUP": "PUP",
         "VOP": "VOP", "ROB": "ROB", "RUB": "RUB", "FOB": "FOB", "BC": "BOX", "PC": "PIPE"}
CODE_RX = re.compile(r"(?:^|[/\s(])(" + "|".join(CODES) + r")(?=[-\s.)/]|$)")
UNDERPASS = {"VUP", "LVUP", "SVUP", "PUP", "RUB"}
GA = re.compile(r"GENERAL\s*ARRANGEMENT|\bG\.\s*A\.\s*D\b", re.I)
N = D.NUM
UNIT = r"\s*(mm|m)?\b"
PATTERNS = {   # labelled values: attr -> regex with (value)(unit)
    "overall_length_m": re.compile(r"(?:OVERALL|TOTAL)\s*LENGTH[^:=\d]{0,20}[:=]?\s*(" + N + ")" + UNIT, re.I),
    "width_m": re.compile(r"(?:WIDTH\s*OF\s*DECK|DECK\s*WIDTH|OVERALL\s*WIDTH)[^:=\d]{0,12}[:=]?\s*(" + N + ")" + UNIT,
                          re.I),
    "carriageway_m": re.compile(r"CARRIAGE\s*WAY\s*[:=]\s*(?:\d\s*[x×X]\s*)?(" + N + ")" + UNIT, re.I),
    "vertical_clearance_m": re.compile(r"VERTICAL\s*CLEARANCE[^:=\d]{0,12}[:=]?\s*(" + N + ")" + UNIT, re.I),
    "skew_deg": re.compile(r"SKEW(?:\s*ANGLE)?\s*[:=]\s*(" + N + r")()", re.I),
}
SPAN_ARR = re.compile(r"SPAN\s*ARRANGEMENT\s*[:=\-]?\s*" + D.ARR.pattern, re.I)
SPAN_M = re.compile(r"(" + N + r")\s*m\s*SPAN\b", re.I)
SPAN_PLUS = re.compile(r"(" + N + r"(?:\s*\+\s*" + N + r")+)\s*m?\s*SPAN\b", re.I)
CC_EXP = re.compile(r"(\d{4,6})\s*(?:\(SK\)\s*)?c\s*/\s*c\s*OF\s*EXP", re.I)
ALONE_ARR = re.compile(r"\(?\s*" + D.ARR.pattern + r"\s*\)?")
BARE = re.compile(r"\d{3,6}")
SUPPORT = re.compile(r"[AP][1-9]\d?")


def chainages(text):
    """chainage.find_all after 'Km.70+980' -> 'Km. 70+980' (the parser will not read a number glued to a dot)."""
    return chainage.find_all(re.sub(r"(?i)(km|ch)\.(?=\d)", r"\1. ", text))


def metres(v, unit, big=200.0):
    v = float(v)
    return v / 1000.0 if unit == "mm" or (not unit and v >= big) else v


def first_type(text):
    hits = [(m.start(), k) for rx, k in TYPES for m in [rx.search(text)] if m]
    return min(hits)[1] if hits else None


def terms_of(m):
    """ARR match -> ([(n, span_m)], third term or None)."""
    n, s, h = int(m.group(1)), metres(m.group(2), None), m.group(3)
    return ([(n, s)] if n and s else []), (metres(h, None) if h else None)


def arrangement(terms):
    return "+".join(f"{n}x{s:g}" for n, s in terms)


def group(spans):
    out = []
    for s in spans:
        if out and abs(out[-1][1] - s) < 1e-6:
            out[-1] = (out[-1][0] + 1, s)
        else:
            out.append((1, s))
    return out


def same(a, b, tol=0.005):
    return a is not None and b is not None and abs(a - b) <= tol * max(abs(a), abs(b), 1e-9) + 1e-9


def support_chains(lines, bare):
    """Dimension chains between support labels (A1 P1 .. A2) in a row: list of (spans_m, line_of_first_dim)."""
    sups = [(ln, ln.text.replace("l", "1").replace("I", "1")) for ln in lines]
    sups = [(ln, t) for ln, t in sups if SUPPORT.fullmatch(t)]
    rows = []
    for ln, t in sorted(sups, key=lambda x: D.center(x[0].bbox)[1]):
        cy = D.center(ln.bbox)[1]
        if rows and abs(rows[-1][-1][2] - cy) < 8:
            rows[-1].append((ln, t, cy))
        else:
            rows.append([(ln, t, cy)])
    out = []
    for row in rows:
        row = sorted({D.center(ln.bbox)[0]: (ln, t, cy) for ln, t, cy in row}.values(), key=lambda r: D.center(r[0].bbox)[0])
        if len(row) < 2 or not any(t.startswith("A") for _, t, _ in row):
            continue
        cy = row[0][2]
        spans, first = [], None
        for (a, _, _), (b, _, _) in zip(row, row[1:]):
            xa, xb = D.center(a.bbox)[0], D.center(b.bbox)[0]
            mid, gap = (xa + xb) / 2, xb - xa
            cand = [(abs(D.center(bl.bbox)[0] - mid), v, bl) for v, bl in bare
                    if abs(D.center(bl.bbox)[1] - cy) < 80 and xa < D.center(bl.bbox)[0] < xb]
            cand = [x for x in cand if x[0] < 0.25 * gap and x[1] >= 2.0]   # a span between supports is >= 2 m
            if not cand:
                spans = []
                break
            _, v, bl = min(cand, key=lambda x: x[0])
            spans.append(v)
            first = first or bl
        if spans:
            out.append((spans, first))
    return out


def read_sheet(lines):
    """Parsed sheet dict or None when the page is not a GAD sheet."""
    offs, text = [], ""
    for ln in lines:
        offs.append(len(text))
        text += ln.text + "\n"
    line_at = lambda pos: lines[max(i for i, o in enumerate(offs) if o <= pos)]
    titles = []
    for m in GA.finditer(text):
        tail = text[m.end(): m.end() + 200]
        typ = first_type(tail[:120])
        chs = chainages(tail[:140])
        arr = ch_line = None
        if chs:   # token lines: the line holding the chainage / the arrangement, not the 'GENERAL ..' line
            end = tail.find(chs[0].raw) + len(chs[0].raw)
            ch_line = line_at(m.end() + end - 1)
            pm = re.search(r"\(\s*" + D.ARR.pattern + r"\s*\)", tail[end:end + 60])
            arr = (terms_of(pm), line_at(m.end() + end + pm.start())) if pm else None
        titles.append((typ, chs[0].m if chs else None, arr, line_at(m.start()), ch_line))
    types = [t for t in titles if t[0]]
    if not types:
        return None
    tline = types[0][3]
    typ = Counter(t[0] for t in types).most_common(1)[0][0]
    type_tokens = [(t[0], t[3]) for t in types]
    for ln in lines:
        if ln not in [t[3] for t in types]:
            for code in CODE_RX.findall(ln.text):
                type_tokens.append((CODES[code], ln))
    sh = {"type": typ, "type_line": tline, "type_ok": sum(t == typ for t, _ in type_tokens) >= 2,
          "type_why": "tokens_disagree" if any(t != typ for t, _ in type_tokens) else "single_token"}
    ch_titles = [t for t in titles if t[1] is not None]
    sh["chainage_m"], sh["ch_line"] = (ch_titles[0][1], ch_titles[0][4]) if ch_titles else (None, None)
    if sh["chainage_m"] is not None:
        hits = {ln for ln in lines for c in chainages(ln.text) if abs(c.m - sh["chainage_m"]) <= 5}
        sh["ch_ok"] = len(hits) >= 2   # distinct lines carrying the same chainage (+-5 m)
    bare = [(metres(ln.text, "mm"), ln) for ln in lines if BARE.fullmatch(ln.text)]
    bare_vals = Counter(round(v, 3) for v, _ in bare)

    def corroborated(v):
        return v is not None and any(same(v, b) for b in bare_vals)

    # labelled values
    lab = {a: [] for a in PATTERNS}
    for ln in lines:
        for a, rx in PATTERNS.items():
            for m in rx.finditer(ln.text):
                lab[a].append((metres(m.group(1), m.group(2) or None) if a != "skew_deg" else float(m.group(1)), ln))
    # title third term: clearance for underpasses, height otherwise
    for t in types:
        if t[2] and t[2][0][1] is not None:
            lab.setdefault("vertical_clearance_m" if typ in UNDERPASS else "height_m", []).append((t[2][0][1], t[2][1]))
    vals = {}
    for a, toks in lab.items():
        if not toks:
            continue
        v, ln = toks[0]
        others = [w for w, l2 in toks[1:] if l2 is not ln]
        ok = any(same(v, w) for w in others) or (a != "skew_deg" and corroborated(v))
        why = "tokens_disagree" if any(not same(v, w) for w in others) else "single_token"
        vals[a] = (v, ln, ok, why)
    # spans
    cands = []   # (terms, line, from_dimension_chain)
    for ln in lines:
        for m in SPAN_ARR.finditer(ln.text):
            cands.append((terms_of(m)[0], ln, False))
    for t in types:
        if t[2] and t[2][0][0]:
            cands.append((t[2][0][0], t[2][1], False))
    for ln in lines:
        for m in SPAN_PLUS.finditer(ln.text):
            cands.append((group([float(x) for x in re.split(r"\s*\+\s*", m.group(1))]), ln, False))
    cands += [(group(sp), ln, True) for sp, ln in support_chains(lines, bare)]
    alone = [ln for ln in lines if ALONE_ARR.fullmatch(ln.text.strip()) and ln not in {c[1] for c in cands}]
    for ln in sorted(alone, key=lambda l: -l.bbox[0]):   # ponytail: right-most first (proposal columns sit right)
        if terms_of(D.ARR.search(ln.text))[0]:
            cands.append((terms_of(D.ARR.search(ln.text))[0], ln, False))
    if cands:
        terms, ln, chain = cands[0]
        tot = lambda ts: sum(n * s for n, s in ts)
        others = [ts for ts, l2, _ in cands[1:] if l2 is not ln]
        ok = any(len(ts) == len(terms) and all(a[0] == b[0] and same(a[1], b[1]) for a, b in zip(ts, terms))
                 for ts in others)
        # a chain's own dims cannot corroborate it
        ok = ok or not chain and all(sum(c for b, c in bare_vals.items() if same(s, b)) >= n for n, s in terms)
        why = "tokens_disagree" if others and not ok else "single_token"
        sh["span"] = (terms, ln, ok, why)
        lv = vals.get("overall_length_m")
        if lv and not lv[2] and same(lv[0], tot(terms), 0.01):
            vals["overall_length_m"] = (lv[0], lv[1], True, "")
    else:   # span length without the number of spans: 'c/c of expansion joint' dims, then '(27.0m SPAN)'
        toks = [(metres(m.group(1), "mm"), ln) for ln in lines for m in CC_EXP.finditer(ln.text)]
        toks += [(float(m.group(1)), ln) for ln in lines for m in SPAN_M.finditer(ln.text)]
        if toks:
            v, ln = toks[0]
            others = [w for w, l2 in toks[1:] if l2 is not ln]
            ok = any(same(v, w) for w in others)
            sh["span_m_only"] = (v, ln, ok, "tokens_disagree" if others and not ok else "single_token")
    sh["vals"] = vals
    return sh


# ponytail: a fixed number of OCR'd pages per volume (first outlined pages in page order) instead of a wall-clock budget,
# which made the OCR'd set depend on machine load. Measured on one outlined 29-page public GAD volume (8 of 21 outlined
# pages OCR'd, one process, shared 8-core machine): 133 s (~16 s per page), ~400 MB peak RSS; at that rate the old
# 90 s clock budget read about 5 pages.
# Upgrade path: OCR in a background job that adds facts after the first report.
OCR_MAX_PAGES = 8
SKIP_REASON = "page budget"


def page_lines(page, ocr, st, max_pages=None):
    """Text-layer lines plus OCR of an outlined page. An outlined page left unread for any reason (page budget, OCR
    off, engine not available, OCR error) counts in st["ocr_skipped"] with its reason, so no rule reads it as empty."""
    lines = D.text_lines(page)
    if page.rect.width >= 1000 and not GA.search(" ".join(l.text for l in lines)):
        why = None
        if not ocr:
            why = "OCR off"
        elif max_pages is not None and st["ocr_pages"] >= max_pages:
            why = SKIP_REASON
        else:
            try:   # no per-page clock either: all tiles of the page, fixed dpi/grid (ocr_lines defaults)
                ol, _ = D.ocr_lines(page, cap_s=math.inf)
            except Exception:
                ol = None
            if ol is None:
                why = "OCR not available"
            else:
                st["ocr_pages"] += 1
                # drop OCR lines that repeat the text layer (would count as a second, non-independent token)
                lines += [o for o in ol if not any(D.dist(o.bbox, t.bbox) == 0 for t in lines)]
        if why:
            st["ocr_skipped"] += 1
            st["ocr_skip_reason"] = why
    return lines


def extract(c, doc, path, pages=None, ocr=True, ocr_max_pages=OCR_MAX_PAGES):
    keys = ("pages", "gad_sheets", "ocr_pages", "ocr_skipped", "with_type", "with_chainage", "with_span",
            "with_length", "with_width", "with_vc", "with_skew", "type_agreed", "chainage_agreed", "span_agreed",
            "length_agreed", "width_agreed", "vc_agreed", "facts", "not_read", "page_errors")
    st = {k: 0 for k in keys}
    try:
        pdf = pymupdf.open(path)
    except Exception:
        st["not_read"] = 1
        return st
    try:
        for pno in sorted(pages) if pages is not None else range(len(pdf)):
            st["pages"] += 1
            try:
                skipped = st["ocr_skipped"]
                lines = page_lines(pdf[pno], ocr, st, ocr_max_pages)
                if st["ocr_skipped"] > skipped:   # coverage: which outlined page was left unread, and why
                    why = st.get("ocr_skip_reason", SKIP_REASON)
                    D.emit(c, doc, "gad_coverage", "ocr_skipped", why, page=pno + 1, agreed=True,
                           extractor=EXTRACTOR, text=f"outlined page {pno + 1} not OCR'd ({why})")
                sh = read_sheet(lines)
            except Exception:
                st["page_errors"] += 1
                D.emit(c, doc, "gad_coverage", "ocr_skipped", "read error", page=pno + 1, agreed=True,
                       extractor=EXTRACTOR, text=f"page {pno + 1} could not be read (read error)")
                st["ocr_skipped"] += 1
                continue
            finally:
                pymupdf.TOOLS.store_shrink(100)
            if sh:
                st["gad_sheets"] += 1
                emit_sheet(c, doc, sh, pno + 1, st)
    finally:
        pdf.close()
    return st


def emit_sheet(c, doc, sh, page, st):
    ch = sh["chainage_m"]
    key = f"{sh['type']}@{ch}" if ch is not None else None
    kw = dict(page=page, extractor=EXTRACTOR, struct=key, chainage_m=ch)
    n = D.emit(c, doc, "structure", "type", sh["type"], line=sh["type_line"], agreed=sh["type_ok"],
               reason=sh["type_why"], **kw)
    n += D.emit(c, doc, "structure", "type_family", FAMILY.get(sh["type"]), line=sh["type_line"],
                agreed=sh["type_ok"], reason=sh["type_why"], **kw)
    st["with_type"] += 1
    st["type_agreed"] += sh["type_ok"]
    if ch is not None:
        n += D.emit(c, doc, "structure", "chainage_m", ch, line=sh["ch_line"], agreed=sh["ch_ok"], unit="m", **kw)
        st["with_chainage"] += 1
        st["chainage_agreed"] += sh["ch_ok"]
    if "span" in sh:
        terms, ln, ok, why = sh["span"]
        for a, v in (("span_arrangement", arrangement(terms)), ("n_spans", sum(t[0] for t in terms)),
                     ("span_m", max(t[1] for t in terms)), ("span_total_m", round(sum(n_ * s for n_, s in terms), 3))):
            n += D.emit(c, doc, "structure", a, v, line=ln, agreed=ok, reason=why,
                        unit=None if a in ("span_arrangement", "n_spans") else "m", **kw)
        st["with_span"] += 1
        st["span_agreed"] += ok
    elif "span_m_only" in sh:
        v, ln, ok, why = sh["span_m_only"]
        n += D.emit(c, doc, "structure", "span_m", v, line=ln, agreed=ok, reason=why, unit="m", **kw)
        st["with_span"] += 1
        st["span_agreed"] += ok
    for a, (v, ln, ok, why) in sh["vals"].items():
        n += D.emit(c, doc, "structure", a, round(v, 3), line=ln, agreed=ok, reason=why,
                    unit="deg" if a == "skew_deg" else "m", **kw)
        tag = {"overall_length_m": "length", "width_m": "width", "vertical_clearance_m": "vc", "skew_deg": "skew"}.get(a)
        if tag:
            st[f"with_{tag}"] += 1
            if f"{tag}_agreed" in st:
                st[f"{tag}_agreed"] += ok
    st["facts"] += n


def summary(st):
    out = dict(st)
    for k in ("type", "chainage", "span", "length", "width", "vc", "skew"):
        out[f"with_{k}_pct"] = D.pct(st.get(f"with_{k}", 0), st.get("gad_sheets", 0))
    return out


if __name__ == "__main__":
    sys.exit(D.cli(sys.modules[__name__], "GAD"))
