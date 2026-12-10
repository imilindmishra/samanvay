"""Schedule A extractor (T-08): existing site features as typed facts.

Tables are classified by header keywords, then by the section heading printed above them
(e.g. "8. Minor Bridges"). Sch A lists features at EXISTING chainage: every row stores the
existing value(s) and `ch_system`; key_chainage_m is the DESIGN chainage only when it is known
(column says design, an existing->design map table, or the text says the two coincide), else None.
"""
import re, sys

import pymupdf

from samanvay import chainage, db
from samanvay.extract import schedtab as S

ROLES = {"SCHEDULE_A"}
EXTRACTOR = "sch_a"

FACTS = {
    "<entity>.from_m / to_m": "range rows: chainage as printed (system in ch_system), m",
    "<entity>.ch_m": "point rows: chainage as printed (system in ch_system), m",
    "<entity>.ch_system": "'existing' or 'design' (which chainage the row's values are in)",
    "<entity>.design_ch_m": "design chainage of the row start, when an existing->design map is known, m",
    "existing_stretch.lanes": "existing lane configuration text ('Two-Lane + PS')",
    "existing_stretch.district": "district/state text",
    "existing_stretch.length_m": "stated length, m",
    "existing_junction.type": "junction category text ('Cross Junction', 'T-Junction')",
    "existing_junction.grade": "'At Grade' / grade-separated text",
    "existing_junction.lhs_road / rhs_road": "category of road on each side (VR, MDR, SH ...)",
    "existing_structure.category": "major_bridge | minor_bridge | rob | grade_separator | underpass | culvert | bridge | structure",
    "existing_structure.type": "type text (merged cells carried down)",
    "existing_structure.span_text": "span arrangement as printed ('3 x 6.0', '1 x 0.9')",
    "existing_structure.deck_width_m": "deck width, m",
    "existing_structure.proposal": "proposal text (Reconstruction / Retained ...)",
    "existing_row.existing_row_m": "existing ROW width, m",
    "existing_row.proposed_row_m": "proposed ROW width, m (Annex-II when given)",
    "existing_row.length_m": "stated length, m",
    "existing_carriageway.carriageway_m": "sum of carriageway widths printed ('7.0 + 7.0' -> 14), m",
    "existing_carriageway.carriageway_text / paved_shoulder_text / service_road_text": "as printed",
    "existing_landuse.land_use": "land use text",
    "existing_builtup.location / side": "settlement name, side text",
    "existing_utility.kind": "EHT | HT/LT | water | gas | utility",
    "existing_summary.<slug>": "Sch A total-number table, e.g. existing_summary.major_bridges = 1",
    "chainage_map.existing_from_m / existing_to_m / design_from_m": "existing->design map piece, m",
    "chainage_map.identity": "1 when the text states existing chainage = design chainage",
    "project.start_m / end_m": "design limits from 'Design Ch. a to Design Ch. b' in the title, m",
}

HEADER_CLASSES = [  # (class, regex on merged header), first match wins
    ("junction", r"junction"),
    ("utility", r"\bkv\b|transformer|pipeline|crossing"),
    ("landuse", r"land use"),
    ("stretch", r"lane config"),
    ("carriageway", r"carriageway"),
    ("row", r"\be?row\b|\bprow\b|right of way"),
    ("structure", r"span|culvert|type of structure|bridge"),
    ("chainage_map", r"(?=.*exist)(?=.*design)"),
]
HEADING_CLASSES = [  # (class, regex on heading); the match closest to the table wins
    ("summary", r"total number"),
    ("junction", r"junction"),
    ("builtup", r"built[- ]?up"),
    ("row", r"right of way"),
    ("structure", r"bridge|culvert|underpass|grade separator|structures"),
    ("chainage_map", r"corresponding|chainage equation"),
]
CATEGORY = [("major_bridge", r"major bridge"), ("minor_bridge", r"minor bridge"), ("rob", r"railway|\brob\b"),
            ("grade_separator", r"grade separator|flyover"), ("underpass", r"underpass|\bvup\b|\bpup\b"),
            ("culvert", r"culvert"), ("bridge", r"bridge")]
ENTITY = {"junction": "existing_junction", "utility": "existing_utility", "landuse": "existing_landuse",
          "stretch": "existing_stretch", "carriageway": "existing_carriageway", "row": "existing_row",
          "structure": "existing_structure", "builtup": "existing_builtup", "chainage_map": "chainage_map",
          "summary": "existing_summary"}
IDENTITY = re.compile(r"(?is)existing\s+chainage\s+(?:coincides|is\s+(?:the\s+)?same|is\s+identical)\w*\s+(?:with|as|to)?\s*(?:the\s+)?design\s+chainage"
                      r"|design\s+chainage\s+(?:coincides|is\s+(?:the\s+)?same|is\s+identical)\w*\s+(?:with|as|to)?\s*(?:the\s+)?existing\s+chainage")
LIMITS = re.compile(r"(?is)design\s+ch\.?\s*(\d{1,3}\s*\+\s*\d{3})\s*(?:to|-|–)\s*design\s+ch\.?\s*(\d{1,3}\s*\+\s*\d{3})")


def last_match(text, classes):
    best, pos = None, -1
    for name, rx in classes:
        for m in re.finditer(rx, text, re.I):
            if m.start() > pos:
                best, pos = name, m.start()
    return best


def classify(t):
    h = S.hdr(t)
    for name, rx in HEADER_CLASSES:
        if re.search(rx, h):
            if name == "chainage_map" and "built" in t.heading.lower():
                return "builtup"
            return name
    if "location" in h and re.search(r"built[- ]?up", t.heading, re.I):
        return "builtup"
    if re.search(r"total number", t.heading, re.I):
        return "summary"
    return last_match(t.heading, HEADING_CLASSES)


def slug(s):
    s = re.sub(r"(?i)\bno\.?\s*of\b", "", s)
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:40] or "item"


def length_m(t, row):
    j = S.col(t, "length")
    v = S.num(S.cell(row, j))
    if v is None:
        return None
    return round(v * 1000, 3) if "km" in t.header[j].lower() else v


def span_text(t, row):
    cols = [j for j, h in enumerate(t.header) if re.search(r"span|\bnos\b", h, re.I)]
    vals = [S.cell(row, j) for j in cols if S.cell(row, j)]
    if len(vals) == 2 and re.fullmatch(r"\d{1,2}", vals[0]):
        return f"{vals[0]} x {vals[1]}"
    return " ".join(vals)


def class_attrs(cls, t, row, state):
    a = {}
    if cls == "junction":
        a["type"] = next((v for v in row if re.search(r"(?i)junction|roundabout|\bcross\b|^[TYX]\s*-", v or "")), None)
        a["grade"] = next((v for v in row if re.search(r"(?i)grade", v or "")), None)
        a["lhs_road"] = S.cell(row, S.col(t, "lhs"))
        a["rhs_road"] = S.cell(row, S.col(t, "rhs"))
    elif cls == "structure":
        j = S.col(t, "type", exclude=("foundation", "sub-", "sub "))
        typ = S.cell(row, j) or (state.get("type") if j is not None else "")
        state["type"] = typ
        cat = last_match(t.heading, CATEGORY) if re.search(r"bridge|culvert|underpass|separator|railway", t.heading, re.I) else None
        a["category"] = cat or last_match(typ or "", CATEGORY) or "structure"
        a["type"] = typ
        a["span_text"] = span_text(t, row)
        a["deck_width_m"] = (S.num(S.cell(row, S.col(t, "width"))), "m")
        a["proposal"] = S.cell(row, S.col(t, "proposal"))
    elif cls == "row":
        a["existing_row_m"] = (S.num(S.cell(row, S.col(t, "erow", "existing row", "existing r.o.w"))), "m")
        a["proposed_row_m"] = (S.num(S.cell(row, S.col(t, "prow", "proposed row", "proposed r.o.w"))), "m")
        a["length_m"] = (length_m(t, row), "m")
    elif cls == "carriageway":
        cw = S.cell(row, S.col(t, "carriageway"))
        a["carriageway_text"] = cw
        a["carriageway_m"] = (sum(float(x) for x in re.findall(r"\d+(?:\.\d+)?", cw)) or None, "m")
        a["paved_shoulder_text"] = S.cell(row, S.col(t, "shoulder"))
        a["service_road_text"] = S.cell(row, S.col(t, "service"))
        a["length_m"] = (length_m(t, row), "m")
    elif cls == "stretch":
        a["lanes"] = S.cell(row, S.col(t, "lane"))
        a["district"] = S.cell(row, S.col(t, "district"))
        a["length_m"] = (length_m(t, row), "m")
    elif cls == "landuse":
        a["land_use"] = S.cell(row, S.col(t, "land use"))
        a["length_m"] = (length_m(t, row), "m")
    elif cls == "builtup":
        a["location"] = S.cell(row, S.col(t, "location"))
        a["side"] = S.cell(row, S.col(t, "remark", "side"))
    elif cls == "utility":
        h = t.heading.lower()
        a["kind"] = ("EHT" if "extra high" in h or "eht" in h else "HT/LT" if "high tension" in h or "ht/lt" in h
                     else "water" if "water" in h else "gas" if "gas" in h else "utility")
    return a


def systems(t, cols, default="existing"):
    out = []
    for j in cols:
        h = t.header[j].lower() if j < len(t.header) else ""
        out.append("design" if "design" in h else "existing" if "exist" in h else default)
    return out


def extract(c, doc, path, pages=None, inspect=None):
    st = {"tables": 0, "tables_classified": 0, "rows": 0, "rows_with_chainage": 0, "chainage_parse_fail": 0,
          "facts": 0, "map_pieces": 0, "identity_map": 0, "not_read": 0}
    try:
        tabs, _ = S.load(path, pages)
        with pymupdf.open(str(path)) as d:
            text = " ".join(d[i].get_text() for i in (pages if pages is not None else range(d.page_count))
                            if 0 <= i < d.page_count)
    except Exception:
        st["not_read"] = 1
        return st
    st["tables"] = len(tabs)
    st["cells"] = S.tables.store_cells(c, doc["id"], tabs)   # every cell, named in a fact or not
    identity = bool(IDENTITY.search(text))
    m = LIMITS.search(text)
    if m:
        for a, v in (("start_m", m.group(1)), ("end_m", m.group(2))):
            db.add_fact(c, doc["id"], "project", a, chainage.parse(v).m, unit="m", extractor=EXTRACTOR,
                        text=m.group(0)[:200], page=None, chainage_m=chainage.parse(v).m, source_role=doc["role"])
            st["facts"] += 1
    classes = [classify(t) for t in tabs]
    # pass 1: existing->design map pieces
    pieces = []
    for t, cls in zip(tabs, classes):
        if cls != "chainage_map":
            continue
        ex_cols = [j for j, h in enumerate(t.header) if "exist" in h.lower()]
        de_cols = [j for j, h in enumerate(t.header) if "design" in h.lower()]
        for row in t.body:
            ex, de = S.row_chainages(row, ex_cols), S.row_chainages(row, de_cols)
            if ex and de:
                pieces.append((ex[0].m, ex[-1].m, de[0].m))
    cmap = chainage.ChainageMap(pieces)
    st["map_pieces"], st["identity_map"] = len(pieces), int(identity)

    def to_design(v, system):
        if system == "design" or identity:
            return v
        return cmap.to_design(v) if pieces else None

    for ti, (t, cls) in enumerate(zip(tabs, classes)):
        if not cls:
            continue
        st["tables_classified"] += 1
        ent = ENTITY[cls]
        if cls == "summary":
            for i, raw in enumerate(t.raw[t.header_rows:]):
                cells = [v for v in raw if v and v.strip()]
                if len(cells) < 2:
                    continue
                # one PDF row may hold several items as multi-line cells: "(a)\n(b)" / "Major ..\nROB .." / "01\n-"
                labels, values = max(cells[:-1], key=len).split("\n"), cells[-1].split("\n")
                if len(labels) != len(values):
                    labels, values = [" ".join(labels)], [" ".join(values)]
                attrs = {slug(l): 0 if v.strip() == "-" else S.num(v) for l, v in zip(labels, values)
                         if v.strip() == "-" or S.num(v) is not None}
                st["facts"] += S.emit(c, doc, t, i, ent, attrs, extractor=EXTRACTOR, section=t.heading[-120:])
            continue
        cols = S.ch_cols(t)
        hc = [j for j, h in enumerate(t.header) if re.search(r"chainage|\bch\b|\bfrom\b|\bto\b", h, re.I)]
        sys_of = dict(zip(cols, systems(t, cols)))
        state = {}
        for i, row in enumerate(t.body):
            if S.skip_row(row, cols) or S.TOTAL.search(" ".join(row[:2])):
                continue
            st["rows"] += 1
            chs, csys = [], None
            for j in cols:
                found = chainage.find_all(S.cell(row, j))
                if found and csys is None:
                    csys = sys_of[j]
                chs += [ch for ch in found if sys_of[j] == csys]
            if not chs:
                st["chainage_parse_fail"] += any(re.search(r"\d", S.cell(row, j)) for j in set(hc) | set(cols))
                continue
            st["rows_with_chainage"] += 1
            attrs = class_attrs(cls, t, row, state)
            first = chs[0].m
            if len(chs) >= 2 and cls not in ("junction", "structure"):
                attrs.update(from_m=(first, "m"), to_m=(chs[1].m, "m"))
            else:
                attrs["ch_m"] = (first, "m")
            attrs["ch_system"] = csys
            de = to_design(first, csys)
            if csys == "existing" and de is not None:
                attrs["design_ch_m"] = (de, "m")
            if cls == "chainage_map":
                ex_cols = [j for j, h in enumerate(t.header) if "exist" in h.lower()]
                de_cols = [j for j, h in enumerate(t.header) if "design" in h.lower()]
                ex, dd = S.row_chainages(row, ex_cols), S.row_chainages(row, de_cols)
                attrs = {"existing_from_m": (ex[0].m, "m") if ex else None, "existing_to_m": (ex[-1].m, "m") if ex else None,
                         "design_from_m": (dd[0].m, "m") if dd else None}
                de = dd[0].m if dd else None
            struct = f"EX-{attrs['category'].upper()}@{first}" if cls == "structure" else None
            st["facts"] += S.emit(c, doc, t, i, ent, attrs, extractor=EXTRACTOR, chainage_m=de, struct=struct,
                                  section=t.heading[-120:])
            if inspect is not None:
                page, _ = t.row_page(i)
                inspect.append({"row_id": f"T{ti}-R{i}", "entity": ent, "page": page,
                                "chainage": " / ".join(ch.raw for ch in chs[:2]),
                                "attrs": "; ".join(f"{k}={v[0] if isinstance(v, tuple) else v}" for k, v in attrs.items()
                                                   if v not in (None, "") and not (isinstance(v, tuple) and v[0] is None)),
                                "row_text": " | ".join(v for v in row if v)})
    if identity:
        db.add_fact(c, doc["id"], "chainage_map", "identity", 1, extractor=EXTRACTOR,
                    text=IDENTITY.search(text).group(0)[:200], source_role=doc["role"])
        st["facts"] += 1
    st["rows_with_chainage_pct"] = round(100.0 * st["rows_with_chainage"] / st["rows"], 2) if st["rows"] else 0.0
    st["chainage_parse_fail_pct"] = round(100.0 * st["chainage_parse_fail"] / st["rows"], 2) if st["rows"] else 0.0
    c.commit()
    return st


def write_inspect(rows, path):
    """Sample-derived spot-check sheet (private/ only)."""
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "sch_a"
    keys = ["row_id", "entity", "page", "chainage", "attrs", "row_text"]
    ws.append(keys)
    for r in rows:
        ws.append([r[k] for k in keys])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


if __name__ == "__main__":
    sys.exit(S.cli(sys.modules[__name__], "SCHEDULE_A"))
