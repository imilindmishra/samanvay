"""Structure counts stated in the main report and the PATSC deck: count table rows and count sentences.

Writes entity `report_structure_count`, key_struct = structure TYPE (sch_b codes, plus VIADUCT), attribute
`stated_count`; one fact per (page/slide, type, value), page = slide number for PPTX. Conservative: when in doubt a
count is not read (a missed count is acceptable, a part read as a total is not).

What is read
- Table rows (PDF visual lines from params.pdf_lines, PPTX table rows): "<serial> <type> <cells>", cells all
  "<n> [Nos.]" or "-"; a type name wrapped over the lines above/below a value-only line is joined. One cell: that
  count. Several cells: the last when it equals the sum of the others (split columns + Total), or the last of two
  when the page/slide has an "existing/current ... proposed" column header. PDF: a page needs >= 2 such rows.
- Sentences / slide bullets / other cells: "<n> [Nos.] [of] <type>" or "<type> [:|=|-] [total [=]] <n> [Nos.]"
  ("Major bridges 04, minor 17" ellipsis and "VUPs" plurals included). "Out of <n> ..." and "<n> ..., of which ..."
  read n as the total.

What is skipped (no count)
- Existing side, PDF: everything under a heading that names existing / current / present / inventory / condition /
  survey, until the next heading of the same or higher level, across pages. Headings: numbered ("3.", "3.2"; level
  = depth), sided ALL-CAPS lines (level 1), table titles "Table ..." (level 6), other short sided lines without
  digits (level 7); a line naming an existing-side word is a heading even if it looks like a column header
  ("Details of Existing Structures"), unless it also says "proposed". Lines repeated from the previous page (running headers) are ignored.
- Existing side, any: a sentence holding existing / current / present / inventory / condition / survey / found /
  fair / poor / damaged / distress; a count or table whose nearest preceding qualifier (200 / 300 chars) is one of
  the heading words above; a slide whose title (short paragraph) names one of them.
- Parts of the project or changes: a sentence naming a section / bypass / package / phase / stretch / km range /
  LHS / RHS / side / realignment, or convert / dismantle / rebuilt / reconstruct / replace / duplicate / further /
  additional / feasibility / earlier / had proposed / previous / good / shape / condition; a sentence giving two
  different counts of one type ("VUP 2 Nos. of ... and VUP 3 Nos. of ...").
- Sub-totals: a count with a part qualifier before it ("of which", "including", "new", "additional", ...); a
  sentence whose verb says widening / reconstruction / repair / retained / rehabilitation / strengthening (unless it
  says "total"); a sentence with a parenthesis holding one of those words, "new" or "existing" (unless "total"), or
  a size ("2 x 2"); a table or slide whose title / heading (or the 12 lines before the table) names
  widening / new / reconstruction / retained / rehabilitation / repair / strengthening, except rows whose split
  columns add up to their Total.
- Viaduct counts are kept whatever the qualifiers: the rule uses them only to accept "major bridges + viaducts".
"""
import re

import pymupdf

from samanvay import db
from samanvay.extract.params import pdf_lines, pptx_lines
from samanvay.extract.sch_b import SUMMARY_NAMES, first_kind

ROLES = {"MAIN_REPORT", "PATSC_PPT"}
FACTS = {"report_structure_count.stated_count": "count per structure TYPE (key_struct), one per table row / sentence "
                                                "mention and page (slide)"}
KINDS = SUMMARY_NAMES + [(re.compile(r"viaduct", re.I), "VIADUCT")]
CELL = r"(?:\d{1,4}(?:\s*nos?\.?)?|[-–—])"
CELLS = re.compile(rf"^(?:\d{{1,3}}[.)]?\s+)??((?:{CELL}\s*)+)$", re.I)
ROW = re.compile(rf"^(?:\d{{1,3}}[.)]?\s+)?([A-Za-z(][^\d]*?)\s+((?:{CELL}\s*)+)$", re.I)
NAME = re.compile(r"^(?:\d{1,3}[.)]?\s+)?([A-Za-z(][^\d|]*)$")
SERIAL = re.compile(r"^\d{1,3}[.)]?$")
SPLIT = re.compile(r"\b(?:new|widen\w*|re-?\s*construct\w*|retain\w*|existing|repair\w*|rehab\w*|additional|"
                   r"strengthen\w*|of\s+which|out\s+of|includ\w*|incl|comprising|among)\b", re.I)
AFTER_SPLIT = re.compile(r"^\s*(?:nos?\.?\s*)?(?:are|is|to\s+be|shall\s+be|will\s+be|proposed\s+(?:to\s+be|for))?\s*"
                         r"(?:new|widen|re-?\s*construct|retain|repair|rehab|strengthen)", re.I)
BEFORE_N = re.compile(r"[A-Za-z,:]\s+(\d{1,4})\s*(?:nos?\.?\s*)?(?:of\s+)?$", re.I)
AFTER_N = re.compile(r"^\s*(?:[|:=–—-]\s*)*(?:(?i:total|nos?\.?)\s*[|:=–—-]?\s*)?(\d{1,4})(?!\d|\.\d|\s*[+x×*@/%])"
                     r"(?!\s*(?i:m|km|mm|cm|metres?|meters?|lane\w*)\b)"
                     r"(?=\s*(?i:nos?\.?|numbers?)?\s*(?:[,;.(|&]|(?i:and|are|is|were|will|shall|have|has|proposed)\b|$|[A-Z]))")
DELIM = re.compile(r"[,;|]|\.\s+(?=[A-Z])")
EXIST_W = r"existing|current|present|inventory|condition|survey\w*"
QUAL = re.compile(rf"\b({EXIST_W})\b|\b(?:proposed|new|design|upgrad\w*|improv\w*|"
                  r"to\s+(?:\d|two|four|six|eight)[\s-]*lan\w*)", re.I)
EXIST_SENT = re.compile(rf"\b(?:{EXIST_W}|found|fair|poor|damaged|distress\w*)\b", re.I)
SPLIT_W = re.compile(r"\b(?:widen\w*|new|re-?\s*construct\w*|retain\w*|rehabilit\w*|repair\w*|strengthen\w*)", re.I)
SPLIT_VERB = re.compile(r"\b(?:widen\w*|re-?\s*construct\w*|repair\w*|retain\w*|rehabilitat\w*|strengthen\w*)", re.I)
PAREN_PART = re.compile(r"\([^()]*\b(?:new|widen\w*|re-?\s*construct\w*|retain\w*|rehabilit\w*|repair\w*|"
                        r"strengthen\w*|existing)\b[^()]*\)", re.I)
SIZE = re.compile(r"\d\s*[x×]\s*\d")
PLACE = re.compile(r"\b(?:section|bypass|package|phase|stretch|between\s+km|LHS|RHS|sides?|realign\w*)\b|"
                   r"\bkm\.?\s*[\d+.]+\s*(?:to|-|–)\s*(?:km)?", re.I)                 # a part of the project
CHANGE = re.compile(r"\b(?:convert\w*|dismantl\w*|rebuilt|re-?\s*construct\w*|replac\w*|duplicat\w*|further|"
                    r"additional|feasibility|earlier|had\s+proposed|previous\w*|good|shape|condition)\b", re.I)
TOTAL = re.compile(r"\btotal\b", re.I)
TOTAL_AFTER = re.compile(r"^\s*(?:nos?\.?)?\s*,?\s*(?:out\s+)?of\s+which\b", re.I)
PLURAL = re.compile(r"\b(L?VUP|SVUP|VOP|[PC]UP|ROB|RUB|FOB)s\b")
ELLIPSIS = {"MJB", "MNB"}
NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,3})(\.?)\s+([A-Za-z][^\d]{2,90})$")
CAPTION = re.compile(r"^table\s+[\w.:-]+\s", re.I)
COLHEAD = re.compile(r"\b(?:sr|s\.\s*no|no|nos|total|type|description|details|unit|qty|remarks)\b", re.I)


def _kind(name):
    return first_kind(PLURAL.sub(r"\1 ", name), KINDS)[0] if name and len(name) <= 60 else None


def _cells(s):
    return [None if re.fullmatch(r"[-–—]", t) else int(t) for t in re.findall(r"\d{1,4}|[-–—]", s)]


def pick(vals, header=""):
    """(count, summed) from a row's value cells; count None = abstain (split columns not adding up, unknown columns).
    summed: the count is the Total of split columns."""
    if not vals or vals[-1] is None:
        return None, False
    if len(vals) == 1:
        return vals[0], False
    if len(vals) >= 3 and vals[-1] == sum(v or 0 for v in vals[:-1]):
        return vals[-1], True
    if len(vals) == 2 and re.search(r"existing|current", header, re.I) and re.search(r"proposed", header, re.I):
        return vals[-1], False
    return None, False


def heading(line):
    """(level, side) when the line is a heading, side 'existing' / 'split' / ''; else None."""
    t = line.strip()
    if not t or len(t) > 100:
        return None
    side = "existing" if re.search(rf"\b(?:{EXIST_W})\b", t, re.I) else "split" if SPLIT_W.search(t) else ""
    m = NUMBERED.match(t)
    if m and (m.group(2) or "." in m.group(1)) and not m.group(3).rstrip().endswith((".", ",")) \
            and not _kind(m.group(3)):
        words = [w for w in m.group(3).split() if len(w) > 3]
        if words and sum(w[0].isupper() for w in words) * 2 >= len(words):
            return m.group(1).count(".") + 1, side
    if CAPTION.match(t):
        return 6, side
    if not side or re.search(r"\d", t) or t.endswith((".", ",")) \
            or (side == "existing" and re.search(r"\bproposed\b", t, re.I)):   # 'Item | Existing | Proposed'
        return None
    if side != "existing" and COLHEAD.search(t):  # 'Sr. | New | Total' column header; existing words always count
        return None
    if t.upper() == t and re.search(r"[A-Z]{3}", t):
        return 1, side
    return (7, side) if len(t) <= 60 else None


def _table(lines, sides=None, repeated=frozenset()):
    """([(type, count, text)], indices of structure-row lines, number of rows) for table rows among visual lines;
    a type name wrapped above/below its value-only line is joined. sides[i] = section side of line i; lines in
    `repeated` (running header) are not part of a table's heading text."""
    sides = sides or [""] * len(lines)
    out, used, ctx, last, nrows = [], set(), "", -9, 0
    names = {i: m.group(1).strip() for i, ln in enumerate(lines) if (m := NAME.match(ln.strip()))}
    header = next((ln for ln in lines if re.search(r"existing|current", ln, re.I) and re.search(r"proposed", ln, re.I)
                   and not re.search(r"\d", ln)), "")       # 'Description | Existing | Proposed' (may repeat below)
    for i, raw in enumerate(lines):
        ln = raw.strip()
        serial = False
        m = ROW.match(ln)
        if m and _kind(m.group(1)):
            name, cells, take = m.group(1), m.group(2), [i]
        elif (m := CELLS.match(ln)) and re.search(r"\d", ln):
            p = names.get(i - 1) if i - 1 not in used else None
            n = names.get(i + 1) if i + 1 not in used else None
            if p and _kind(p):
                name, take = p, [i - 1, i]
            elif p and n and _kind(f"{p} {n}"):
                name, take = f"{p} {n}", [i - 1, i, i + 1]
            elif n and _kind(n):
                name, take = n, [i, i + 1]
            else:
                continue
            cells, serial = m.group(1), True
        else:
            continue
        if take[0] - last > 3:                # a new table: its heading text decides existing / sub-total
            ctx = " ".join(x for x in lines[max(0, take[0] - 12):take[0]] if x not in repeated)
        last = take[-1]
        nrows += 1
        used.update(take)
        side = sides[i]
        if side == "existing" or existing(ctx[-300:]):
            continue
        vals = _cells(cells)
        cnt, summed = pick(vals, header)
        if cnt is None and serial and len(vals) > 1 and re.match(r"\d+\s+(?![Nn])", cells):   # leading serial no.
            cnt, summed = pick(vals[1:], header)
        if cnt is not None and (summed or (side != "split" and not SPLIT_W.search(ctx))):
            out.append((_kind(name), cnt, ln))
    return out, used, nrows


def table_rows(lines):
    """[(type, count, text)] for table rows among visual lines; one row alone is no table."""
    rows, _, n = _table(lines)
    return rows if n >= 2 else []


def _mask(text):
    """Parenthesised text -> spaces, 'VUPs' -> 'VUP ' (same length, spans kept)."""
    return PLURAL.sub(r"\1 ", re.sub(r"\([^()]*\)", lambda m: " " * len(m.group()), text))


def existing(before):
    """Is the nearest qualifier before a count about the existing road? ('Existing 2-Lane to 4-Lane' re-qualifies)."""
    last = None
    for last in QUAL.finditer(before):
        pass
    return bool(last and last.group(1))


def text_counts(text, context=""):
    """[(type, count, clause)] from free text; sentences (and 'n Nos. Next item' runs) are read one at a time.
    A count whose nearest preceding qualifier (within 200 chars, context included) is existing-side is skipped."""
    cuts = [0] + [m.end() for m in re.finditer(r"[.;]\s+(?=[A-Z])", _mask(text))] + [len(text)]
    out = []
    for a, b in zip(cuts, cuts[1:]):
        for k, n, clause, pos in _unit_counts(text[a:b]):
            if k == "VIADUCT" or not existing((context + " " + text[:a + pos])[-200:]):
                out.append((k, n, clause))
    return out


def _unit_counts(text):
    t = _mask(text)
    hits, taken = [], []

    def add(m, k):
        if not any(m.start() < e and m.end() > s for s, e in taken):
            end = m.end() + len(re.match(r"\w*", t[m.end():]).group())     # 'bridge|s'
            hits.append((m.start(), end, k)); taken.append((m.start(), end))
    for rx, k in KINDS:
        for m in rx.finditer(t):
            add(m, k)
    kinds = {k for _, _, k in hits}
    for word, k in ((r"major", "MJB"), (r"minor", "MNB"), (r"box", "BOX"), (r"pipe", "PIPE"), (r"slab", "SLAB")):
        if (k in ELLIPSIS and kinds & ELLIPSIS) or (k not in ELLIPSIS and kinds & {"BOX", "PIPE", "SLAB", "CULVERT"}):
            for m in re.finditer(rf"\b{word}\b(?=\s*[:=–-]?\s*\d)", t, re.I):   # 'Major bridges 04, minor 17'
                add(m, k)
    hits.sort()
    if not hits:
        return []
    prev_end = [0] + [e for _, e, _ in hits[:-1]]
    nxt = [s for s, _, _ in hits[1:]] + [len(t)]
    before = [BEFORE_N.search(t[pe:s]) for pe, (s, _, _) in zip(prev_end, hits)]
    after = [AFTER_N.match(t[e:ns]) for (_, e, _), ns in zip(hits, nxt)]
    use_before = before[0] is not None        # the first mention sets the order: '03 major bridges, 23 minor ...'
    total = TOTAL.search(t)
    verb_split = SPLIT_VERB.search(t) and not total
    part = EXIST_SENT.search(text) or SIZE.search(text) or (PAREN_PART.search(text) and not total) \
        or PLACE.search(text) or CHANGE.search(text)
    out = []
    for i, (s, e, k) in enumerate(hits):
        m = before[i] if use_before else after[i]
        if not m:
            continue
        a, b = (prev_end[i] + m.start(1), e) if use_before else (s, e + m.end(1))
        lo = max([0] + [x.end() for x in DELIM.finditer(t, 0, a)])
        hi = next((x.start() for x in DELIM.finditer(t, b)), len(t))
        if k == "VIADUCT":
            pass
        elif part:
            continue                          # existing-side sentence, sizes, '(widening)' parts
        elif re.search(r"\bout\s+of\s*$", t[lo:a], re.I) or TOTAL_AFTER.match(t[b:]):
            if re.search(r"\b(?:new|existing|additional)\b", t[min(a, s):b], re.I):
                continue                      # 'out of 14 minor bridges, ...' / '14 minor bridges, of which ...'
        elif (SPLIT.search(t[lo:b]) and not TOTAL.search(t[lo:b]) or AFTER_SPLIT.match(t[b:hi]) or verb_split):
            continue                          # a part ('04 new minor bridges', 'of which 4 box culverts')
        out.append((k, int(m.group(1)), text[lo:hi].strip(), min(a, s)))
    vals = {}
    for k, n, _, _ in out:
        vals.setdefault(k, set()).add(n)
    if any(len(v) > 1 for k, v in vals.items() if k != "VIADUCT"):
        return [r for r in out if r[0] == "VIADUCT"]   # two counts of one type in a sentence: parts (spans, sides)
    return out


def _pptx(path):
    """{slide: [(type, count, text, bbox)]} from table rows and paragraphs. A slide whose title (a paragraph of at
    most 100 chars) is existing-side gives nothing; a sub-total title keeps only rows whose split columns add up."""
    slides = {}
    for no, text, bbox in pptx_lines(path):
        slides.setdefault(no, []).append((text, bbox))
    out = {}
    for no, items in slides.items():
        titles = " ".join(t for t, _ in items if " | " not in t and len(t) <= 100)
        side = "existing" if heading_side(titles) == "existing" else "split" if SPLIT_W.search(titles) else ""
        ctx, rows = "", []
        for text, bbox in items:
            cells = [x.strip() for x in text.split(" | ")]
            cells = [x for x in cells if x][1 if cells and SERIAL.match(cells[0]) else 0:]
            if len(cells) >= 2 and _kind(cells[0]) and all(re.fullmatch(CELL, x, re.I) for x in cells[1:]):
                cnt, summed = pick(_cells(" ".join(cells[1:])), ctx[-300:])
                ok = cnt is not None and side != "existing" and not existing(ctx[-300:] + " " + cells[0]) \
                    and (summed or side != "split")
                found = [(_kind(cells[0]), cnt, text)] if ok else []
            else:
                found = [r for r in text_counts(text, ctx) if r[0] == "VIADUCT" or not side]
            rows += [(k, n, s, bbox) for k, n, s in found]
            ctx += " " + text
        out[no] = rows
    return out


def heading_side(text):
    """'existing' when the text names an existing-side word without also naming 'proposed' (a column header)."""
    return "existing" if re.search(rf"\b(?:{EXIST_W})\b", text, re.I) and not re.search(r"\bproposed\b", text, re.I) \
        else ""


def _pdf(path):
    out, prev, stack = {}, frozenset(), []         # stack: open headings [(level, side)], carried across pages
    with pymupdf.open(path) as d:
        for pno, page in enumerate(d, 1):
            lines = [t for t, _ in pdf_lines(page)]
            sides = []
            for ln in lines:
                h = None if ln in prev else heading(ln)     # running header lines are no headings
                if h:
                    stack[:] = [x for x in stack if x[0] < h[0]] + [h]
                sides.append("existing" if any(s == "existing" for _, s in stack)
                             else "split" if any(s == "split" for _, s in stack) else "")
            rows, used, n = _table(lines, sides, prev)
            if n < 2:                          # one row is no table: its line is read as text
                rows, used = [], set()
            segs, cur = [], None               # runs of text lines with one section side
            for i, ln in enumerate(lines):
                if i in used or ln in prev:
                    continue
                if cur is None or cur[0] != sides[i]:
                    cur = [sides[i], []]; segs.append(cur)
                cur[1].append(ln)
            prev = frozenset(lines)
            found = list(rows)
            for side, seg in segs:
                found += [r for r in text_counts(" ".join(seg)) if not side or r[0] == "VIADUCT"]
            out[pno] = [(k, n, s, (list(hit[0]) if (hit := page.search_for(s[:80])) else None)) for k, n, s in found]
    return out


def extract(c, doc, path):
    stats = {"pages": 0, "counts": 0}
    pages = _pptx(path) if str(path).lower().endswith(".pptx") else _pdf(path)
    for pno, rows in pages.items():
        seen = set()
        for kind, cnt, text, bbox in rows:
            if (kind, cnt) in seen:          # a table row also read as text, or a repeated mention
                continue
            seen.add((kind, cnt))
            db.add_fact(c, doc["id"], "report_structure_count", "stated_count", cnt, page=pno, bbox=bbox,
                        extractor="report_counts", struct=kind, text=text[:200], source_role=doc["role"])
            stats["counts"] += 1
        stats["pages"] += bool(rows)
    return stats
