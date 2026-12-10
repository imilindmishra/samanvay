"""Schedule C (project facilities) and Schedule D (specifications) extractor (T-11).

Sch C: facility tables are recognised by header, then by the section heading closest above the table
("5. Truck Lay Byes"); each row with a chainage becomes `facility` facts.
Sch D: design-parameter table -> `param`; code citations anywhere in the text (predefined identifier
list: IRC:n, IRC:SP:n, IS:n, MoRTH revision) -> `code`; deviation table -> `deviation` (substantive) or
`deviation_ref` (points to another schedule: suppresses only a check whose value is read from that schedule); Table D1 / "deviation in
design speed" stretches -> `speed_restriction` + `deviation.design_speed` coverage points.
Code citations are also read from Sch C text (source_role tells them apart).
Sch C section reader: numbered headings outside tables ("5." and "Truck Lay Byes" may sit on separate lines) ->
`section.heading`; one `facility_section.type` presence fact per facility heading, per classified facility table and
per provision sentence ("Bus bays shall be provided at ...") so C21 sees facilities listed without a chainage.
Sch D deviation rows also keep clause, item and description as separate `deviation_row` facts (same extract).
"""
import bisect, re, sys

import pymupdf

from samanvay import chainage, db
from samanvay.extract import sch_b, tcs_dwg, schedtab as S

ROLES = {"SCHEDULE_C", "SCHEDULE_D"}
EXTRACTOR = "sch_cd"
COVER_STEP_M = 200  # ponytail: engine matches a deviation at +/-100 m, so ranges become points every 200 m

FACTS = {
    "facility.type": "bus_shelter | bus_bay | truck_layby | toll_plaza | lighting | rest_area | plantation | pedestrian | om_centre | viewpoint",
    "facility.side": "LHS / RHS / BHS / Both as printed",
    "facility.count": "number of units on the row (Nos.)",
    "facility.lanes": "toll lanes on the row",
    "facility.from_m / to_m": "range rows (lighting, plantation), design chainage, m",
    "facility.length_m": "stated length, m",
    "facility key": "key_chainage_m = design chainage of the row; key_struct = '<TYPE>@<m>'",
    "code.citation": "cited code with edition when printed: 'IRC:SP:84-2019', 'IRC:37', 'IS:456-2000', 'MoRTH:5th Revision'; key_struct = code without edition",
    "code.edition": "edition year as printed ('2019'); key_struct = code without edition",
    "param.<key>": "Sch D design parameters: design_speed_kmph, terrain, lanes, lane_width_m, paved_shoulder_m, "
                   "earthen_shoulder_m, median_m, row_m, max_superelevation_pct, ruling_gradient_pct, design_msa, "
                   "design_period_years (unit set)",
    "deviation.<key>": "substantive Sch D deviation. key in radius | gradient | clearance | design_speed | row | "
                       "cross_section | sight_distance | structure | lighting | road_furniture | safety_barrier | "
                       "pedestrian | utility | other. value = description; key_struct = manual clause; "
                       "key_chainage_m = location (None = whole project). Ranges: one fact every 200 m from..to. "
                       "TCS-scoped deviations use attribute '<key>:TCS-n' (chainage None).",
    "deviation_value.<element>": "value a substantive cross_section/row deviation permits, read from its text "
                                 "('paved shoulder reduced to 1.5 m'). element in paved_shoulder_m | earthen_shoulder_m | "
                                 "median_m | service_road_m | carriageway_m | lane_width_m | row_m; unit m; same extract "
                                 "as the deviation fact(s) of that row; absent when the entry states no value",
    "deviation_ref.<key>": "deviation that refers to another schedule ('as per Schedule B / TCS'): covers values read from that schedule",
    "speed_restriction.from_m / to_m / length_m / speed_kmph / radius_m": "Table D1 / design-speed deviation stretch rows",
    "deviation_row.clause / item / description": "each printed cell of a Sch D deviation row as its own value; same "
                                                 "extract (row, page) as that row's deviation facts; key_struct = clause",
    "section.heading": "Sch C numbered section heading read outside tables; value = title, key_struct = number",
    "facility_section.type": "Sch C facility present (same classes as facility.type): a facility heading, a classified "
                             "facility table (with or without chainage rows) or a provision sentence; no chainage",
}

FACILITY = [("bus_bay", r"\bbus\s*-?\s*(?:lay\s*-?\s*)?bays?\b(?:\s*(?:with|and|&)\s*(?:(?:bus|passenger)\s*)?shelters?)?"), ("bus_shelter", r"\b(?:bus|passenger)\s*(?:stop\s*)?shelters?\b"), ("truck_layby", r"truck"), ("toll_plaza", r"toll"),
            ("lighting", r"lighting|high\s*-?\s*mast|street\s*-?\s*lights?|luminaires?"),
            ("rest_area", r"\brest\s*areas?\b|\bwayside"), ("plantation", r"plantation|\btrees?\b"),
            ("pedestrian", r"pedestrian"), ("om_centre", r"maintenance cent"), ("viewpoint", r"viewpoint")]
DEV_KEYS = [("clearance", r"clearance"), ("radius", r"radius|horizontal curve"), ("gradient", r"gradient"),
            ("design_speed", r"design speed|\bspeed\b"), ("row", r"right of way|\bp?row\b"),
            ("sight_distance", r"sight distance"), ("structure", r"structure"),
            ("cross_section", r"cross[- ]section|shoulder|median|service|slip road|lane width|carriageway"),
            ("lighting", r"lighting"), ("road_furniture", r"delineator|marker|stud|sign"),
            ("safety_barrier", r"barrier"), ("pedestrian", r"pedestrian"), ("utility", r"utility")]
PARAMS = [("design_speed_kmph", r"design speed", "km/h"), ("terrain", r"terrain", None),
          ("lane_width_m", r"lane width", "m"), ("lanes", r"(number|no\.?) of lanes", None),
          ("paved_shoulder_m", r"paved shoulder", "m"), ("earthen_shoulder_m", r"earthen shoulder", "m"),
          ("median_m", r"median", "m"), ("row_m", r"right of way|\brow\b", "m"),
          ("max_superelevation_pct", r"superelevation", "%"), ("ruling_gradient_pct", r"ruling gradient", "%"),
          ("design_msa", r"design traffic|\bmsa\b", "msa"), ("design_period_years", r"design period", "years")]

YEAR = r"(?:\s*[-–:,(]\s*|\s+)(19[5-9]\d|20[0-2]\d)(?!\d)"
SEP = r"\s*[:\-.\s]\s*"
CODE = re.compile(rf"\b(IRC{SEP}SP|IRC|IS){SEP}(\d{{1,5}})(?!\d)(?:{YEAR})?", re.I)
MORTH = re.compile(r"\bMO(?:S)?RT\s*&?\s*H\b[^.\n]{0,80}?\b(\d)(?:st|nd|rd|th)\s+revision", re.I | re.S)
RADIUS = re.compile(r"(?i)radius\s+(?:of\s+)?(\d+(?:\.\d+)?)\s*m\b")
ELEMENTS = [("paved_shoulder_m", r"paved\s*shoulders?"), ("earthen_shoulder_m", r"earthen\s*shoulders?"),
            ("median_m", r"median"), ("service_road_m", r"(?:service|slip)(?:\s*/\s*slip)?\s*roads?"),
            ("carriageway_m", r"carriageway"), ("lane_width_m", r"lane\s*width|width\s*of\s*(?:each\s*)?lanes?"),
            ("row_m", r"right\s*of\s*way|\bp?row\b")]
WIDTH = re.compile(r"(?i)(?<![\d.])(\d+(?:\.\d+)?)\s*(mm|m\b|metres?\b|meters?\b|mtrs?\b)")
REDUCE = re.compile(r"(?i)\b(?:reduc|restrict|narrow|decreas)\w*")
# A permitted width is stored only on positive evidence: a proposed-side cue tied to that width. Cues printed
# right after a width ('1.5 m provided', '1.5 m has been adopted', '1.5 m instead of 2.5 m') win over the last
# cue in the 40 characters before it ('Proposed 1.5 m', 'reduced to 1.5 m', 'as per Manual 2.5 m').
PROP_AFTER = r"propos\w*|provid\w*|adopt\w*|permit\w*|allow\w*|instead\s+of|in\s+place\s+of|in\s+lieu\s+of|(?:as\s+)?against"
PROP_BEFORE = r"propos\w*|provid\w*|adopt\w*|permit\w*|allow\w*|(?:reduc|restrict|narrow)\w*\s+to"
STANDARD = (r"standard|required|requirement|desirable|minimum|normal|codal|specified|manual|"
            r"as\s+per\s+(?:the\s+)?(?:manual|schedule|IRC|MoRTH|standard|code)\w*|IRC\b[:\w-]*|MoRTH|"
            r"instead\s+of|in\s+place\s+of|in\s+lieu\s+of|against")
VERB = r"(?:(?:has|have|is|are|was|were|being|been|be|shall|will|to)\s+)*"
AFTER = re.compile(rf"(?i)^\s*[(\[]?\s*{VERB}(?:(?P<p>{PROP_AFTER})|(?P<s>{STANDARD}))\b")
BEFORE = re.compile(rf"(?i)\b(?:(?P<p>{PROP_BEFORE})|(?P<s>{STANDARD}))\b")
# a limit, a range or a negation is not a permitted width: abstain for the element
ABSTAIN = re.compile(r"(?i)\b(?:below|less\s+than|under|up\s*to|upto|maximum|max|not|cannot|can't|impossible|"
                     r"deleted|omitted|unavailable|nil|without|var(?:y|ies|ying|iable)|range|between)\b")


def _side(seg, ws, i, reduce):
    """'P' (proposed), 'S' (standard) or None for width ws[i] of an element's entry."""
    m = AFTER.match(seg[ws[i].end():ws[i + 1].start() if i + 1 < len(ws) else len(seg)])
    if m:
        return "P" if m.group("p") else "S"
    pre = seg[max(ws[i - 1].end() if i else 0, ws[i].start() - 40):ws[i].start()]
    if reduce and re.search(r"(?i)\bto\s*$", pre):
        return "P"
    if reduce and re.search(r"(?i)\bfrom\s*$", pre):
        return "S"
    cues = list(BEFORE.finditer(pre))
    return ("P" if cues[-1].group("p") else "S") if cues else None


def permitted_widths(desc):
    """{element: metres} a deviation text permits. Read from the element's whole entry (up to the next element
    word, across sentences). Conservative: the value is stored only when exactly one width is tied to the proposed
    side by a cue ('Standard 2.5 m, Proposed 1.5 m', 'reduced from 2.5 m to 1.5 m', '1.5 m instead of 2.5 m',
    '2.5 m as per Manual; 1.5 m adopted'); a bare width, a limit ('below 2.0 m'), a range or a negation ('not
    provided', 'could not be acquired') gives no value. Elements without a value are left out."""
    text = re.sub(r"\s+", " ", desc or "")
    hits = sorted((m.start(), m.end(), k) for k, rx in ELEMENTS for m in re.finditer(rx, text, re.I))
    out, found = {}, {}
    for n, (a, b, k) in enumerate(hits):
        end = min([h[0] for h in hits[n + 1:] if h[0] >= b] + [len(text)])
        seg = text[b:end]
        if ABSTAIN.search(seg):
            found[k] = None                   # any limit/negation in the element's entry: no value at all
            continue
        ws = list(WIDTH.finditer(seg))
        reduce = bool(REDUCE.search(seg))
        found.setdefault(k, [])
        if found[k] is not None:
            found[k] += [w for i, w in enumerate(ws) if _side(seg, ws, i, reduce) == "P"]
    for k, prop in found.items():
        if prop is not None and len(prop) == 1:
            v = float(prop[0].group(1))
            out[k] = v / 1000 if prop[0].group(2).lower() == "mm" else v
    return out


def _mentions(text, classes):
    """[(start, end, class)] in text order; a mention inside a longer one ('bus shelter' in 'bus bays with bus
    shelters') does not count."""
    hits = [(m.start(), m.end(), name) for name, rx in classes for m in re.finditer(rx, text or "", re.I)]
    return sorted(h for h in hits if not any(o[0] <= h[0] and h[1] <= o[1] and (o[1] - o[0]) > (h[1] - h[0])
                                             for o in hits))


def last_match(text, classes):
    """Class of the last mention in text."""
    hits = _mentions(text, classes)
    return hits[-1][2] if hits else None


def all_matches(text, classes):
    """Every class mentioned in text, in order, once each ('Truck Lay-byes and Bus Bays' -> both)."""
    return list(dict.fromkeys(h[2] for h in _mentions(text, classes)))


def first_match(text, classes):
    return next((n for n, rx in classes if re.search(rx, text or "", re.I)), None)


def norm_code(m):
    kind = re.sub(r"\W", "", m.group(1)).upper()
    base = {"IRCSP": "IRC:SP", "IRC": "IRC", "IS": "IS"}[kind] + f":{int(m.group(2))}"
    return base, m.group(3)


def code_facts(c, doc, d, pages, st):
    seen = set()
    for i in pages:
        page = d[i]
        text = re.sub(r"\s+", " ", page.get_text().replace("–", "-").replace("—", "-"))
        found = [(norm_code(m), m.group(0)) for m in CODE.finditer(text)]
        found += [(("MoRTH", f"{m.group(1)}th Revision"), m.group(0)) for m in MORTH.finditer(text)]
        for (base, ed), raw in found:
            if (base, ed, i) in seen:
                continue
            seen.add((base, ed, i))
            cit = f"{base}:{ed}" if base == "MoRTH" else f"{base}-{ed}" if ed else base
            rects = page.search_for(raw.split()[0]) if raw.split() else []
            bb = [round(x, 1) for x in rects[0]] if rects else None
            db.add_fact(c, doc["id"], "code", "citation", cit, page=i + 1, bbox=bb, extractor=EXTRACTOR,
                        text=raw[:120], struct=base, source_role=doc["role"])
            st["code_citations"] += 1
            if ed:
                db.add_fact(c, doc["id"], "code", "edition", ed, page=i + 1, bbox=bb, extractor=EXTRACTOR,
                            text=raw[:120], struct=base, source_role=doc["role"])


def cover_points(a, b):
    if b is None or b <= a:
        return [a]
    pts = list(range(a, b, COVER_STEP_M))
    return pts + [b]


# "5." / "2.1" / "6.1." (a bare "5" is a page/serial number), Roman "IV." / "(iv)" / "iv)", lettered "(a)" / "a)"
HEAD_NO = r"(\d{1,2}(?:\.\d{1,2})+\.?|\d{1,2}\.|\(?[ivxIVX]{1,4}[.)]|\([a-z]\)|[a-z]\))"
HEAD = re.compile(rf"^{HEAD_NO}(?:\s+(\S.*))?$")
PROSE = re.compile(r"(?i)\b(?:shall|will|should|must|is|are|be|been|was|were)\b")
DELETED = re.compile(r"(?i)^\W*(?:deleted|nil|not\s+applicable|n\.?\s?a\.?)\W*$")
# a sentence whose subject is the facility and that states it is provided ("The truck lay-bye shall be provided at")
PROVIDE = re.compile(r"(?i)(?:^|(?<=[.;:]\s)|(?<=\n))[ \t]*([A-Za-z(][^.;:\n]{0,60}?(?:\n[^.;:\n]{0,40}?)?)\s+(?:shall|will|are\s+to|is\s+to|are\s+proposed\s+to|"
                     r"is\s+proposed\s+to)\s+(?:also\s+)?be\s+(?:provided|constructed|located|developed|built)\b")
NEGATED = re.compile(r"(?i)^\s*no\b|\bnot?\b|\bwithout\b")
SUBJECT_HEAD = 25   # the facility must open the subject ("The truck lay-bye ..."), not qualify it ("Lighting at truck ...")


def _subject_facility(subj, classes=FACILITY):
    hits = [(m.start(), name) for name, rx in classes for m in re.finditer(rx, subj, re.I)]
    return min(hits)[1] if hits and min(hits)[0] <= SUBJECT_HEAD and not NEGATED.search(subj) else None


def _title_ok(t):
    t = t.strip()
    return (2 <= len(t) <= 90 and t[0].isupper() and t[-1] not in ";,:" and not PROSE.search(t)
            and not LIST_END.search(t)                    # "Highway lighting; and": a list item
            and not re.search(r"[a-z]{2}\.\s+[A-Z]", t))   # a sentence end inside the line: prose, not a title


def sections(lines):
    """[{page, bbox, no, title, body: [line]}] from page_lines output [(page, y, bbox, text)]: a numbered heading
    starts a section; the number may be printed on its own line with the title on the next line. Lines before the
    first heading are dropped (not under a heading)."""
    out, i = [], 0
    while i < len(lines):
        page, _, bbox, txt = lines[i]
        m = HEAD.match(txt.strip())
        title = (m.group(2) or "").strip() if m else ""
        step = 1
        if m and not title and i + 1 < len(lines) and lines[i + 1][0] == page and not HEAD.match(lines[i + 1][3].strip()):
            title, step = lines[i + 1][3].strip(), 2
        if m and _title_ok(title):
            out.append({"page": page, "bbox": bbox, "no": m.group(1).rstrip("."), "title": title, "body": []})
        elif out:
            out[-1]["body"].append(lines[i])
            step = 1
        i += step
    return out


def provisions(text, classes=None):
    """[(start, ftype, sentence)]: sentences of text (lines joined by newlines) whose subject is a facility and that
    state it is provided ("Bus Bays shall be provided at 07 locations"). A line start counts as a sentence start only
    when the line begins with a capital (otherwise it is a wrapped line)."""
    out = []
    for m in PROVIDE.finditer(text):
        subj = m.group(1)
        if m.start() and text[m.start() - 1] == "\n" and not subj[0].isupper():
            continue
        ft = _subject_facility(subj, classes or FACILITY)
        if ft:
            out.append((m.start(), ft, m.group(0).strip()[:200]))
    return out


LIST_END = re.compile(r"(?i)\s*(?:[;,]|[;,]\s*(?:and|or))\s*$")


def list_items(lines):
    """[(page, bbox, ftype, text)]: facilities named in labelled list items ("a) Toll plaza;", "(e) Truck lay-bay; and"),
    the label possibly on the line above. Presence only: list items are not section headings."""
    out = []
    for i, (page, _, bbox, txt) in enumerate(lines):
        m = HEAD.match(txt.strip())
        if not m:
            continue
        item = (m.group(2) or "").strip()
        if not item and i + 1 < len(lines) and lines[i + 1][0] == page:
            item = lines[i + 1][3].strip()
        if LIST_END.search(item) and len(item) <= 80 and item[:1].isalpha():
            out += [(page, bbox, ft, f"list: {m.group(1)} {item}") for ft in all_matches(item, FACILITY)]
    return out


def section_facilities(secs):
    """[(page, bbox, ftype, text)]: facility named by a section heading, or the subject of a provision sentence in a
    section's text. A section whose title or first line says Deleted / Nil / Not applicable gives nothing."""
    out = []
    for s in secs:
        if DELETED.match(s["title"]) or (s["body"] and DELETED.match(s["body"][0][3])):
            continue
        for ft in all_matches(s["title"], FACILITY):   # every facility the title names
            out.append((s["page"], s["bbox"], ft, f"{s['no']} {s['title']}"))
        text, starts = "", []
        for ln in s["body"]:
            starts.append(len(text))
            text += ln[3].strip() + "\n"
        for start, ft, sentence in provisions(text):
            ln = s["body"][bisect.bisect_right(starts, start) - 1]
            out.append((ln[0], ln[2], ft, sentence))
    return out


def sch_c_sections(c, doc, lines, st):
    secs = sections(lines)
    for s in secs:
        db.add_fact(c, doc["id"], "section", "heading", s["title"][:200], page=s["page"], bbox=s["bbox"],
                    extractor=EXTRACTOR, text=f"{s['no']} {s['title']}"[:200], struct=s["no"], source_role=doc["role"])
        st["headings"] += 1
    for page, bbox, ft, txt in section_facilities(secs) + list_items(lines):
        db.add_fact(c, doc["id"], "facility_section", "type", ft, page=page, bbox=bbox, extractor=EXTRACTOR,
                    text=txt, source_role=doc["role"])
        st["facility_sections"] += 1


def sch_c_tables(c, doc, tabs, st):
    for t in tabs:
        h = S.hdr(t)
        ftype = first_match(h, FACILITY) or last_match(t.heading, FACILITY)
        if not ftype:
            continue
        if t.body:   # presence even when no row has a chainage (item lists, note rows, locations by reference)
            db.add_fact(c, doc["id"], "facility_section", "type", ftype, page=t.page, bbox=[round(x, 1) for x in t.bbox],
                        extractor=EXTRACTOR, text=f"table: {t.heading[-120:]} | {S.hdr(t)[:80]}", source_role=doc["role"])
            st["facility_sections"] += 1
        cols = S.ch_cols(t)
        hc = [j for j, x in enumerate(t.header) if re.search(r"chainage|\bch\b|\bfrom\b|\bto\b|location", x, re.I)]
        ccols = sorted(set(cols) | set(hc))
        for i, row in enumerate(t.body):
            if S.skip_row(row, cols) or S.TOTAL.search(" ".join(row[:2])):
                continue
            chcells = " ".join(S.cell(row, j) for j in ccols)
            if not re.search(r"\d", chcells):
                continue
            if S.REF.search(chcells) and not S.row_chainages(row, ccols):
                st["facility_rows_reference"] += 1      # "as per Schedule B": a pointer, not a location
                continue
            st["facility_rows"] += 1
            chs = S.row_chainages(row, ccols)
            if not chs:
                continue
            st["facility_rows_parsed"] += 1
            a = {"type": ftype, "side": S.cell(row, S.col(t, "side", "lhs", "left"))}
            if len(chs) >= 2:
                a.update(from_m=(chs[0].m, "m"), to_m=(chs[1].m, "m"))
            a["count"] = S.num(S.cell(row, S.col(t, "nos", "number")))
            a["lanes"] = S.num(S.cell(row, S.col(t, "lane")))
            j = S.col(t, "length")
            a["length_m"] = (S.num(S.cell(row, j)), "m")
            st["facts"] += S.emit(c, doc, t, i, "facility", a, extractor=EXTRACTOR, chainage_m=chs[0].m,
                                  struct=f"{ftype.upper()}@{chs[0].m}", section=t.heading[-120:])


def sch_d_tables(c, doc, tabs, st):
    d1_rows, dev_texts = [], []
    for t in tabs:
        h = S.hdr(t)
        if "deviation" in h and S.col(t, "description", "deviation") is not None:
            jd = S.col(t, "description", "deviation")
            ji, jc = S.col(t, "item"), S.col(t, "clause")
            for i, row in enumerate(t.body):
                desc, item = S.cell(row, jd), S.cell(row, ji)
                if not desc and not item:
                    continue
                st["deviation_rows"] += 1
                key = first_match(item, DEV_KEYS) or first_match(desc, DEV_KEYS) or "other"
                chs = chainage.find_all(desc)
                tcs = sorted({tcs_dwg.tcs_id(m) for m in tcs_dwg.TCS.finditer(desc)})
                ref = bool(S.REF.search(desc)) and not chs and not tcs
                ent = "deviation_ref" if ref else "deviation"
                dev_texts.append((chs, desc))
                if ent == "deviation" and chs:
                    targets = [(key, p) for p in cover_points(chs[0].m, chs[1].m if len(chs) > 1 else None)]
                elif ent == "deviation" and tcs:
                    targets = [(f"{key}:{x}", None) for x in tcs]
                else:
                    targets = [(key, None)]
                ex = S.tables.store_row(c, doc["id"], t, i, extractor=EXTRACTOR, section="deviations")
                for attr, ch in targets:
                    db.insert_fact(c, extract_id=ex, entity=ent, key_chainage_m=ch, key_struct=S.cell(row, jc).strip() or None,
                                   attribute=attr, value=f"{item}: {desc}"[:300], source_role=doc["role"])
                    st["facts"] += 1
                if ent == "deviation" and key in ("cross_section", "row"):
                    for el, v in permitted_widths(desc).items():
                        db.insert_fact(c, extract_id=ex, entity="deviation_value", key_struct=S.cell(row, jc).strip() or None,
                                       attribute=el, value=f"{v:g}", unit="m", source_role=doc["role"])
                        st["facts"] += 1
                clause = S.cell(row, jc).strip()
                for attr, v in (("clause", clause), ("item", item.strip()), ("description", desc.strip())):
                    if v:   # each printed cell of the row as its own named value
                        db.insert_fact(c, extract_id=ex, entity="deviation_row", key_struct=clause or None,
                                       attribute=attr, value=v[:2000], source_role=doc["role"])
                        st["facts"] += 1
                st["deviations" if ent == "deviation" else "deviation_refs"] += 1
            continue
        if S.col(t, "parameter") is not None or (t.ncols == 2 and S.col(t, "value") is not None):
            for i, row in enumerate(t.body):
                label, val = (row + ["", ""])[:2]
                hit = next(((k, u) for k, rx, u in PARAMS if re.search(rx, label, re.I)), None)
                if not hit or not val:
                    continue
                k, u = hit
                v = val if u is None and k == "terrain" else S.num(val)
                st["facts"] += S.emit(c, doc, t, i, "param", {k: (v, u)}, extractor=EXTRACTOR, section="parameters")
                st["params"] += 1
            continue
        if re.search(r"speed", h + " " + t.heading[-200:], re.I) and len(S.ch_cols(t)) >= 1:
            cols = S.ch_cols(t)
            for i, row in enumerate(t.body):
                chs = S.row_chainages(row, cols)
                if len(chs) < 2 or S.TOTAL.search(" ".join(row[:2])):
                    continue
                speed = S.num(S.cell(row, S.col(t, "speed")))
                rj = S.col(t, "radius")
                d1_rows.append((t, i, chs, speed, S.num(S.cell(row, rj)) if rj is not None else None,
                                S.num(S.cell(row, S.col(t, "length")))))
    for t, i, chs, speed, radius, length in d1_rows:
        if radius is None:   # radius printed in the deviation text for the same stretch
            radius = next((float(m.group(1)) for dchs, txt in dev_texts if dchs and dchs[0].m == chs[0].m
                           for m in [RADIUS.search(txt)] if m), None)
        st["d1_rows"] += 1
        a = {"from_m": (chs[0].m, "m"), "to_m": (chs[1].m, "m"), "length_m": (length, "m"),
             "speed_kmph": (speed, "km/h"), "radius_m": (radius, "m")}
        st["facts"] += S.emit(c, doc, t, i, "speed_restriction", a, extractor=EXTRACTOR, chainage_m=chs[0].m,
                              section="table_d1")
        ex = S.tables.store_row(c, doc["id"], t, i, extractor=EXTRACTOR, section="table_d1")
        for p in cover_points(chs[0].m, chs[1].m):
            db.insert_fact(c, extract_id=ex, entity="deviation", key_chainage_m=p, attribute="design_speed",
                           value=f"design speed {speed:g} km/h {chs[0]} to {chs[1]}" if speed else f"{chs[0]} to {chs[1]}",
                           unit=None, source_role=doc["role"])
            st["facts"] += 1


class _Pages:
    """The schedule's own pages of a (possibly combined) PDF, for sch_b.page_lines (page numbers stay absolute)."""

    def __init__(self, d, plist):
        self.pages = [d[i] for i in plist]
        self.page_count = len(self.pages)

    def __iter__(self):
        return iter(self.pages)


def extract(c, doc, path, pages=None):
    st = {k: 0 for k in ("tables", "facility_rows", "facility_rows_parsed", "facility_rows_reference", "code_citations",
                         "params", "deviation_rows", "deviations", "deviation_refs", "d1_rows", "facts", "not_read",
                         "headings", "facility_sections", "headings_not_read")}
    lines = []
    try:
        tabs, _ = S.load(path, pages)
        with pymupdf.open(str(path)) as d:
            plist = [i for i in (pages if pages is not None else range(d.page_count)) if 0 <= i < d.page_count]
            code_facts(c, doc, d, plist, st)
            if doc["role"] != "SCHEDULE_D":
                try:   # a failed heading read must not lose the table facts
                    lines = sch_b.page_lines(_Pages(d, plist), tabs)[0]
                except Exception:
                    st["headings_not_read"] = 1
    except Exception:
        st["not_read"] = 1
        return st
    st["tables"] = len(tabs)
    if doc["role"] == "SCHEDULE_D":
        sch_d_tables(c, doc, tabs, st)
    else:
        sch_c_tables(c, doc, tabs, st)
        sch_c_sections(c, doc, lines, st)
    st["facility_rows_parsed_pct"] = round(100.0 * st["facility_rows_parsed"] / st["facility_rows"], 2) if st["facility_rows"] else 0.0
    c.commit()
    return st


if __name__ == "__main__":
    sys.exit(S.cli(sys.modules[__name__], "SCHEDULE_C"))
