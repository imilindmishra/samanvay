"""Plan & profile reader (T-16): words + geometry, one page at a time (sheets can be 4+ MB of vectors each).

Per sheet:
- range: title-block range ('125+000 to 126+000', 'FROM CH. 10+000 TO CH. 15+000') and tick series (a collinear
  run of bare chainage labels, or the scattered 100 m plan ticks). VERIFIED when two of these agree within 50 m at
  both ends; a service-road sheet without a title range keeps its widest tick series, NOT_VERIFIABLE (no_title_range).
- curve boxes: lines within 70 pt of (and nearest to) an 'HIP CH.' anchor: R, Lc, Ls1, Ls2, design speed, e(%). Radius VERIFIED by
  the alignment strip label 'R=250m' elsewhere on the sheet; Lc by 'L=112.2m'; Ls by 'Ls=90m'; e by the
  super-elevation row 'RHS=7.00%'; design speed by another design-speed label.
- structure callouts: a type token ('TYPE: BOX CULVERT', 'B.C', 'PUP', 'MINOR BRIDGE') + the nearest chainage token
  within 40 pt (+ span 'SPAN: 2X10m' / '1X7.0 M' within 40 pt); tokens with the same type and chainage (+-5 m) are
  one structure. VERIFIED when two such tokens exist (structure-detail table + 'TYPE:' callout) AND the chainage lies
  inside the sheet range (+-100 m); else NOT_VERIFIABLE (single_token | outside_sheet_range, e.g. existing ch.).
  Span (arrangement, n_spans, span_m) is printed once per structure even on real sheets, so it is VERIFIED when
  ANCHORED: read within 40 pt of a token of a structure whose type and chainage are VERIFIED, and every span read
  for that structure agrees; else NOT_VERIFIABLE (single_token | tokens_disagree | the type/chainage reason).
- gradients 'G=0.80%': VERIFIED by the grade computed from the two PVI labels ('PVI CH.' + 'EL.') around it.
"""
import re, sys
from collections import defaultdict
from statistics import median

import pymupdf

from samanvay import chainage, tables
from samanvay.extract import drawing as D
from samanvay.extract.gad import CODES as GAD_CODES, first_type
from samanvay.extract.sch_b import FAMILY

ROLES = {"PLAN_PROFILE"}
EXTRACTOR = "pp"
AGREE_M, CALLOUT_PT, BOX_PT = 50, 40.0, 70.0

FACTS = {
    "pp_sheet.from_m / to_m": "sheet chainage range, m (key_chainage_m = from_m)",
    "pp_sheet.kind": "main | service_road (title says SERVICE ROAD / SLIP ROAD)",
    "curve.hip_m": "HIP chainage, m (key_struct 'HIP@<m>', key_chainage_m = HIP)",
    "curve.radius_m / lc_m / transition_m (Ls1) / ls2_m": "curve box values, m (names as samanvay.extract.curves)",
    "curve.design_speed_kmph": "design speed printed in the curve box",
    "curve.superelevation_pct": "e(%) printed in the curve box",
    "structure.type / type_family / chainage_m": "P&P structure callout (codes as Sch B), key_struct '<TYPE>@<m>'",
    "structure.span_arrangement / n_spans / span_m": "span printed in the callout ('2X10m' -> 2x10); verified when "
                                                      "anchored to a structure whose type + chainage verify",
    "junction.chainage_m / type": "junction callout ('TYPE: CROSS JUNCTION')",
    "grade.grade_pct": "gradient label, % (key_chainage_m = start PVI when matched)",
    "grade.from_m / to_m": "PVI chainages bracketing the label, m (only when PVI labels exist)",
    "grade.length_m": "'L=' printed with the grade, m",
    "vcurve.elevation_m": "PVI elevation, m (key_struct 'PVI@<m>', key_chainage_m = PVI chainage)",
    "<entity>.not_verifiable": "'<attr>:<reason>'; reasons single_token, tokens_disagree, no_title_range, "
                               "outside_sheet_range, no_pvi",
}

PLUS = r"\d{1,3}\+\d{3}(?:\.\d+)?"
RANGE = re.compile(r"(?:FROM\s*)?(?:CH\.?\s*)?(" + PLUS + r")\s*(?:TO|to|To|-|–)\s*(?:CH\.?\s*)?(" + PLUS + ")")
BARE_CH = re.compile(PLUS)
N = r"(\d+(?:\.\d+)?)"
BOX = {"radius_m": re.compile(r"^R\s*=\s*" + N, re.I), "lc_m": re.compile(r"^Lc\s*=\s*" + N, re.I),
       "transition_m": re.compile(r"^Ls1?\s*=\s*" + N, re.I), "ls2_m": re.compile(r"^Ls2\s*=\s*" + N, re.I),
       "design_speed_kmph": re.compile(r"Design\s*Speed\s*(?:\(V\))?\s*=\s*" + N, re.I),
       "superelevation_pct": re.compile(r"\be\s*\(%\)\s*=\s*" + N, re.I)}
HIP = re.compile(r"\bHIP\b|\bH\.I\.P\b", re.I)
STRIP = {"radius_m": re.compile(r"(?:^|\s)R\s*=\s*" + N + r"\s*m\b"), "lc_m": re.compile(r"(?:^|\s)L\s*=\s*" + N + r"\s*m\b"),
         "transition_m": re.compile(r"(?:^|\s)Ls\s*=\s*" + N + r"\s*m\b")}
SUPER = re.compile(r"[LR]HS\s*=\s*-?" + N + r"\s*%")
SPEED = re.compile(r"DESIGN\s*SPEED\s*(?:\(V\))?\s*=\s*" + N, re.I)
GRADE = re.compile(r"\bG\s*=\s*(-?\d+(?:\.\d+)?)\s*%")
GLEN = re.compile(r"^L\s*=\s*" + N + r"\s*m$")
PVI = re.compile(r"\b(?:PVI|VIP|V\.I\.P)\b\s*(?:CH\.?)?\s*(" + PLUS + ")", re.I)
ELEV = re.compile(r"^(?:EL\.?|R\.?L\.?|LEVEL)\s*[:=]?\s*" + N, re.I)
SHORT_CODES = {"B.C": "BOX", "BC": "BOX", "P.C": "PIPE", "PC": "PIPE", "HPC": "PIPE", "S.C": "SLAB", "SC": "SLAB",
               **GAD_CODES}
SPAN = re.compile(r"(?:SPAN\s*:?\s*)?" + D.ARR.pattern, re.I)


def ranges_and_ticks(lines):
    titles = []
    for ln in lines:
        if BARE_CH.fullmatch(ln.text):
            continue
        for m in RANGE.finditer(re.sub(r"(?i)\b(km|ch)\.(?=\d)", r"\1. ", ln.text)):
            a, b = chainage.parse(m.group(1)), chainage.parse(m.group(2))
            if a and b and 0 < b.m - a.m <= 10000:
                titles.append(((a.m, b.m), ln))
    bare = [(chainage.parse(ln.text).m, ln) for ln in lines if BARE_CH.fullmatch(ln.text)]
    groups = defaultdict(list)
    for v, ln in bare:
        groups[("x", round(ln.bbox[0] / 2))].append((v, ln))
        groups[("y", round(ln.bbox[1] / 2))].append((v, ln))
    series, used = [], set()
    for g in sorted(groups.values(), key=len, reverse=True):
        if len(g) >= 4 and not used & {id(ln) for _, ln in g}:
            used |= {id(ln) for _, ln in g}
            series.append(((min(v for v, _ in g), max(v for v, _ in g)), g[0][1]))
    plan = sorted({v for v, ln in bare if id(ln) not in used and v % 100 == 0})
    best = []
    for i in range(len(plan)):   # longest run of plan ticks with gaps <= 200 m
        j = i
        while j + 1 < len(plan) and plan[j + 1] - plan[j] <= 200:
            j += 1
        if j - i + 1 > len(best):
            best = plan[i:j + 1]
    if len(best) >= 3:
        ln = next(l for v, l in bare if v == best[0])
        series.append(((best[0], best[-1]), ln))
    return titles, series


def sheet_range(lines):
    titles, series = ranges_and_ticks(lines)
    toks = titles + series
    if not toks:
        return None
    (rng, ln) = titles[0] if titles else max(series, key=lambda s: s[0][1] - s[0][0])
    ok = any(abs(r[0] - rng[0]) <= AGREE_M and abs(r[1] - rng[1]) <= AGREE_M for r, l2 in toks if l2 is not ln)
    why = "single_token" if titles else "no_title_range"
    if not ok and titles and len(toks) > 1:
        why = "tokens_disagree"
    return rng, ln, ok, why


def curve_boxes(lines):
    anchors = [ln for ln in lines if HIP.search(ln.text)]
    attr_lines = [(a, rx.search(ln.text), ln) for ln in lines for a, rx in BOX.items()
                  if len(ln.text) <= 40 and rx.search(ln.text)]   # box lines are short; sheet headers are not
    boxes = []
    for an in anchors:
        ch = chainage.parse(an.text)
        if ch:
            boxes.append({"hip_m": (ch.m, an), "_anchor": an, "_lines": {id(an)}})
    if not boxes:
        return []
    for a, m, ln in attr_lines:   # each line goes to its nearest anchor; per attribute the nearest line wins
        g, box = min(((D.dist(ln.bbox, b["_anchor"].bbox), b) for b in boxes), key=lambda x: x[0])
        if g <= BOX_PT and (a not in box or g < box["_gap"][a]):
            box[a] = (float(m.group(1)), ln)
            box.setdefault("_gap", {})[a] = g
    for b in boxes:
        b["_lines"] |= {id(b[a][1]) for a in BOX if a in b}
    boxes = [b for b in boxes if "radius_m" in b]
    # second tokens: strip labels / super-elevation / design-speed lines that belong to no box
    in_box = set().union(*(b["_lines"] for b in boxes)) if boxes else set()
    free = [ln for ln in lines if id(ln) not in in_box]
    strip = {a: [float(m.group(1)) for ln in free for m in rx.finditer(ln.text)] for a, rx in STRIP.items()}
    strip["superelevation_pct"] = [float(m.group(1)) for ln in free for m in SUPER.finditer(ln.text)]
    strip["design_speed_kmph"] = [float(m.group(1)) for ln in free for m in SPEED.finditer(ln.text)]
    strip["ls2_m"] = strip["transition_m"]
    for b in boxes:
        b["_ok"] = {}
        for a in BOX:
            if a in b:
                tol = 0.06 if a == "lc_m" else 0.51 if a.endswith("_m") else 0.001
                b["_ok"][a] = any(abs(v - b[a][0]) <= tol for v in strip.get(a, ()))
    return boxes


def structure_type(text):
    t = text.strip()
    t2 = re.sub(r"(?i)^TYPE\s*:\s*", "", t)
    if t2.upper() in SHORT_CODES:
        return SHORT_CODES[t2.upper()]
    if len(t2) <= 30 or t != t2:
        if re.search(r"(?i)junction", t2) or t != t2 and re.search(r"(?i)intersection", t2):
            return "JUNCTION"   # a bare 'ROAD INTERSECTION' is a legend entry
        return first_type(t2)
    return None


def callouts(lines, rng):
    out = []
    chs = [(c, ln) for ln in lines for c in chainage.find_all(ln.text)[:1]]
    spans = [ln for ln in lines if SPAN.fullmatch(ln.text.strip().rstrip("Mm").strip()) or
             re.match(r"(?i)SPAN\s*:", ln.text)]
    for ln in lines:
        typ = structure_type(ln.text)
        if not typ:
            continue
        cands = [(D.dist(ln.bbox, l2.bbox), c, l2) for c, l2 in chs if D.dist(ln.bbox, l2.bbox) <= CALLOUT_PT]
        if not cands:
            continue
        _, c, cl = min(cands, key=lambda x: x[0])
        ok = bool(rng) and rng[0] - 100 <= c.m <= rng[1] + 100
        sp = [(D.dist(ln.bbox, s.bbox), s) for s in spans if D.dist(ln.bbox, s.bbox) <= CALLOUT_PT]
        span = None
        if sp and typ != "JUNCTION":
            s = min(sp, key=lambda x: x[0])[1]
            m = D.ARR.search(s.text)
            if m:
                span = ((int(m.group(1)), float(m.group(2))), s)
        same = next((o for o in out if o["type"] == typ and abs(o["ch"] - c.m) <= 5), None)
        if same:   # second token for the same structure (structure-detail table + 'TYPE:' callout)
            same["tokens"] += 1
            same["span"] = same["span"] or span
            same["spans"] += [span[0]] if span else []
            continue
        out.append({"type": typ, "line": ln, "ch": c.m, "ch_line": cl, "in_range": ok, "span": span, "tokens": 1,
                    "spans": [span[0]] if span else [],
                    "jtype": re.sub(r"(?i)^TYPE\s*:\s*", "", ln.text).strip() if typ == "JUNCTION" else None})
    for o in out:
        o["ok"] = o["in_range"] and o["tokens"] >= 2
        o["span_ok"] = o["ok"] and len(set(o["spans"])) == 1   # anchored: one span value on a verified structure
    return out


def grades(lines):
    pvis = []
    for ln in lines:
        m = PVI.search(ln.text)
        if m:
            el = [(D.dist(ln.bbox, l2.bbox), float(e.group(1)), l2) for l2 in lines
                  for e in [ELEV.search(l2.text)] if e and D.dist(ln.bbox, l2.bbox) <= 15]
            pvis.append((chainage.parse(m.group(1)).m, min(el)[1] if el else None, ln))
    pvis.sort(key=lambda p: p[0])
    pairs = [(a, b) for a, b in zip(pvis, pvis[1:]) if a[1] is not None and b[1] is not None and b[0] > a[0]]
    out = []
    for ln in lines:
        for m in GRADE.finditer(ln.text):
            g = float(m.group(1))
            ln_len = [(D.dist(ln.bbox, l2.bbox), float(GLEN.match(l2.text).group(1))) for l2 in lines
                      if GLEN.match(l2.text) and D.dist(ln.bbox, l2.bbox) <= 15]
            match = [(a, b) for a, b in pairs if abs(100 * (b[1] - a[1]) / (b[0] - a[0]) - g) <= 0.011]
            cx = D.center(ln.bbox)
            match.sort(key=lambda ab: abs((D.center(ab[0][2].bbox)[0] + D.center(ab[1][2].bbox)[0]) / 2 - cx[0]))
            out.append({"grade": g, "line": ln, "len": min(ln_len)[1] if ln_len else None,
                        "pvi": match[0] if match else None, "why": "no_pvi" if not pvis else "tokens_disagree"})
    return out, pvis


def extract(c, doc, path, pages=None):
    st = {k: 0 for k in ("sheets", "sheets_with_range", "sheets_range_agreed", "service_road_sheets", "curve_boxes",
                         "curve_radius_agreed", "structure_callouts", "callouts_agreed", "callout_spans", "spans_agreed",
                         "junction_callouts", "grades", "grades_agreed", "pvis", "facts", "timeouts", "not_read")}
    try:
        pdf = pymupdf.open(path)
    except Exception:
        st["not_read"] = 1
        return st
    try:
        for pno in (pages if pages is not None else range(len(pdf))):
            st["sheets"] += 1
            try:
                with tables.time_cap(30):
                    lines = D.text_lines(pdf[pno])
            except tables.PageTimeout:
                st["timeouts"] += 1
                continue
            finally:
                pymupdf.TOOLS.store_shrink(100)
            emit_page(c, doc, lines, pno + 1, st)
    finally:
        pdf.close()
    return st


def emit_page(c, doc, lines, page, st):
    n = 0
    E = lambda ent, a, v, ln, ok, why="single_token", **kw: D.emit(c, doc, ent, a, v, line=ln, page=page, agreed=ok,
                                                                    reason=why, extractor=EXTRACTOR, **kw)
    r = sheet_range(lines)
    rng = r[0] if r else None
    if r:
        (a, b), ln, ok, why = r
        n += E("pp_sheet", "from_m", a, ln, ok, why, chainage_m=a, unit="m")
        n += E("pp_sheet", "to_m", b, ln, ok, why, chainage_m=a, unit="m")
        st["sheets_with_range"] += 1
        st["sheets_range_agreed"] += ok
    if any(re.search(r"(?i)(service|slip)\s*road\s*plan", ln.text) for ln in lines):
        st["service_road_sheets"] += 1
        n += E("pp_sheet", "kind", "service_road", None, True, chainage_m=rng[0] if rng else None)
    elif r:
        n += E("pp_sheet", "kind", "main", None, True, chainage_m=rng[0])
    for bx in curve_boxes(lines):
        hip, an = bx["hip_m"]
        key = dict(struct=f"HIP@{hip}", chainage_m=hip)
        n += E("curve", "hip_m", hip, an, True, unit="m", **key)
        for a in BOX:
            if a in bx:
                n += E("curve", a, bx[a][0], bx[a][1], bx["_ok"][a],
                       unit="km/h" if a == "design_speed_kmph" else "%" if a == "superelevation_pct" else "m", **key)
        st["curve_boxes"] += 1
        st["curve_radius_agreed"] += bx["_ok"]["radius_m"]
    for co in callouts(lines, rng):
        why = "single_token" if co["in_range"] else "outside_sheet_range" if rng else "no_title_range"
        if co["type"] == "JUNCTION":
            key = dict(struct=f"JUNCTION@{co['ch']}", chainage_m=co["ch"])
            n += E("junction", "chainage_m", co["ch"], co["ch_line"], co["ok"], why, unit="m", **key)
            n += E("junction", "type", co["jtype"], co["line"], co["ok"], why, **key)
            st["junction_callouts"] += 1
            continue
        key = dict(struct=f"{co['type']}@{co['ch']}", chainage_m=co["ch"])
        n += E("structure", "type", co["type"], co["line"], co["ok"], why, **key)
        n += E("structure", "type_family", FAMILY.get(co["type"]), co["line"], co["ok"], why, **key)
        n += E("structure", "chainage_m", co["ch"], co["ch_line"], co["ok"], why, unit="m", **key)
        if co["span"]:
            (k, s), sl = co["span"]
            swhy = "tokens_disagree" if co["ok"] else why
            for a, v in (("span_arrangement", f"{k}x{s:g}"), ("n_spans", k), ("span_m", s)):
                n += E("structure", a, v, sl, co["span_ok"], swhy, unit="m" if a == "span_m" else None, **key)
            st["callout_spans"] += 1
            st["spans_agreed"] += co["span_ok"]
        st["structure_callouts"] += 1
        st["callouts_agreed"] += co["ok"]
    gs, pvis = grades(lines)
    for g in gs:
        ok = g["pvi"] is not None
        a, b = (g["pvi"][0][0], g["pvi"][1][0]) if ok else (None, None)
        key = dict(chainage_m=a, struct=f"G@{a}" if ok else None)
        n += E("grade", "grade_pct", g["grade"], g["line"], ok, g["why"], unit="%", **key)
        if ok:
            n += E("grade", "from_m", a, g["line"], True, unit="m", **key)
            n += E("grade", "to_m", b, g["line"], True, unit="m", **key)
        if g["len"] is not None:
            n += E("grade", "length_m", g["len"], g["line"], False, unit="m", **key)
        st["grades"] += 1
        st["grades_agreed"] += ok
    for ch, el, ln in pvis:
        if el is not None:
            n += E("vcurve", "elevation_m", el, ln, False, chainage_m=ch, struct=f"PVI@{ch}", unit="m")
            st["pvis"] += 1
    st["facts"] += n


def summary(st):
    return dict(st, sheets_with_range_pct=D.pct(st.get("sheets_with_range", 0), st.get("sheets", 0)),
                sheets_range_agreed_pct=D.pct(st.get("sheets_range_agreed", 0), st.get("sheets", 0)))


if __name__ == "__main__":
    sys.exit(D.cli(sys.modules[__name__], "PLAN_PROFILE"))
