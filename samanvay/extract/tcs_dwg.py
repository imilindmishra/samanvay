"""TCS drawing reader (T-17): typical cross-section sheets -> `tcs_type` facts. Words + geometry only
(find_tables costs ~25 s per CAD page and finds nothing useful here).

Per sheet: TCS id from the sheet text ('TCS-1', 'TCS- 9'; an index sheet listing several ids gets none); every
dimension string (visible text: '7000' mm, '3.500' / '2.5 m' m) is given to the nearest element label (visible or
invisible text) within 30 pt; crust lines '40 mm BC' / '250 mm WET MIX MACADAM (WMM)'; 'CAMBER 2.5%'; 'PROW 60.000 m'.
Two-token rule: a width / crust / camber value is VERIFIED when it occurs twice on the sheet (left and right halves of
the section); otherwise agreement 0 + tcs_type.not_verifiable = '<attr>:single_token|tokens_disagree'.
Second readings of a width from the same sheet without a second label match (never a single token on its own):
- mirror pair: the same value at the mirrored position about the section centre (midpoint of the two carriageway
  copies), on the same baseline, whatever label it went to;
- median closure: a printed overall dimension = 2 x (carriageway + paved shoulder [+ other verified symmetric parts])
  + median within the print precision, with exactly one unverified quantity; used only when exactly one combination
  closes on the sheet.
Variant sheets keep their letter: 'TCS-n (A)' / 'TCS-n(A)' -> 'TCS-nA', as the schedules write them.
"""
import re, sys, time
from collections import Counter

import pymupdf

from samanvay import tables
from samanvay.extract import drawing as D

ROLES = {"TCS_DRAWINGS"}
EXTRACTOR = "tcs_dwg"
LABEL_GAP = 30.0   # pt between a dimension string and its element label

FACTS = {
    "tcs_type.<element>_m": "element width, m; element in carriageway paved_shoulder earthen_shoulder median "
                            "service_road separator footpath utility shy (key_struct = TCS id, e.g. 'TCS-1')",
    "tcs_type.row_m": "(P)ROW width printed on the sheet, m",
    "tcs_type.crossfall_pct": "smallest CAMBER % on the sheet (carriageway)",
    "tcs_type.shoulder_crossfall_pct": "largest CAMBER % when it differs (shoulders)",
    "tcs_type.crust_<layer>_mm": "layer thickness, mm; layer in bc dbm sdbc bm wmm gsb pqc dlc subgrade",
    "tcs_type.subgrade_cbr_pct": "effective subgrade CBR printed with the crust, %",
    "tcs_type.not_verifiable": "'<attr>:<reason>' for a value seen only once (or with disagreeing copies)",
    "tcs_sheet.tcs_type": "TCS id of the sheet (one fact per sheet with an id; page = sheet)",
}

TCS = re.compile(r"\bTCS\s*[-–]?\s*(\d{1,3})(?:\s*\(\s*([A-Z])\s*\)|([A-Z])\b|\b)", re.I)
MIRROR_TOL = 3.0   # pt: mirrored midpoint vs section centre, and same baseline


def tcs_id(m):
    """TCS match -> 'TCS-21 (A)' / 'TCS-21(a)' / 'TCS-21A' -> 'TCS-21A', 'tcs 021' -> 'TCS-21' (the schedules' form)."""
    return f"TCS-{int(m.group(1))}{m.group(2) or m.group(3) or ''}".upper()


def norm_tcs(s):
    """First TCS id in a string, normalised as tcs_id (shared by the drawing and schedule readers), else None."""
    m = TCS.search(str(s or ""))
    return tcs_id(m) if m else None
ELEMENTS = [(re.compile(p, re.I), k) for p, k in [
    (r"SERVICE\s*ROAD|SLIP\s*ROAD", "service_road"), (r"PAVED\s*SHOULDER|^PAVED$", "paved_shoulder"),
    (r"EARTHEN\s*SHOULDER|GRANULAR\s*SHOULDER|^EARTHEN$", "earthen_shoulder"), (r"\bMEDIAN\b", "median"),
    (r"SEPARATOR", "separator"), (r"FOOT\s*PATH", "footpath"), (r"UTILITY", "utility"), (r"\bSHY\b", "shy"),
    (r"CARR\w*\s*WAY", "carriageway")]]
DIM = re.compile(r"(\d{1,5}(?:\.\d{1,3})?)\s*(m|mm)?")
ROW = re.compile(r"\bP?ROW\b\D{0,12}?(\d+(?:\.\d+)?)\s*m\b", re.I)
CAMBER = re.compile(r"CAMBER\s*(\d+(?:\.\d+)?)\s*%", re.I)
LAYERS = {"bc": r"BC|BITUMINOUS\s*CONCRETE", "sdbc": r"SDBC", "bm": r"BM|BITUMINOUS\s*MACADAM",
          "dbm": r"DBM|DENSE\s*BITUMINOUS\s*MACADAM", "wmm": r"(?:REINFORCED\s*)?(?:WMM|WET\s*MIX\s*MACADAM)",
          "gsb": r"GSB|GRANULAR\s*SUB[\s-]*BASE", "pqc": r"PQC|PAVEMENT\s*QUALITY\s*CONCRETE",
          "dlc": r"DLC|DRY\s*LEAN\s*CONCRETE", "subgrade": r"SUB[\s-]*GRADE"}
CRUST = re.compile(r"(\d{2,4})\s*mm\s*(?:THK\.?\s*)?(" + "|".join(f"(?:{p})" for p in
                   sorted(LAYERS.values(), key=len, reverse=True)) + r")\b", re.I)
CBR = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:effective\s*)?CBR", re.I)


def layer_of(name):
    for k in ("dbm", "sdbc", "bc", "bm", "wmm", "gsb", "pqc", "dlc", "subgrade"):   # longest codes first
        if re.fullmatch(LAYERS[k], name.strip(), re.I) or re.search(r"\(" + k + r"\)", name, re.I):
            return k
    return None


def dim_value(text):
    m = DIM.fullmatch(text.strip())
    if not m:
        return None
    v, unit = float(m.group(1)), m.group(2)
    if unit == "mm" or (not unit and "." not in m.group(1) and v >= 100):
        v /= 1000.0
    return v if 0.1 <= v <= 100 else None


def _cx(ln):
    return (ln.bbox[0] + ln.bbox[2]) / 2


def _cy(ln):
    return (ln.bbox[1] + ln.bbox[3]) / 2


def _verified(vals):
    """The value read at least twice (the first most common), else None."""
    if not vals:
        return None
    v, n = Counter(round(w, 3) for w, _ in vals).most_common(1)[0]
    return v if n >= 2 else None


def _half_res(text):
    """Half the print resolution of a dimension string, m ('20200' mm -> 0.0005, '20.2' -> 0.05)."""
    m = DIM.fullmatch(text.strip())
    s, unit = m.group(1), m.group(2)
    if unit == "mm" or (not unit and "." not in s and float(s) >= 100):
        return 0.0005
    return 0.5 * 10 ** -(len(s.split(".")[1]) if "." in s else 0)


def _widths(tok):
    return [a for a in tok if a.endswith("_m") and a != "row_m"]


def mirror_pairs(tok, dims):
    """Mirror pair (module notes). Mutates tok; -> {attr: note}."""
    cw = tok.get("carriageway_m", [])
    v = _verified(cw)
    pair = [ln for w, ln in cw if round(w, 3) == v]
    if v is None or len(pair) != 2 or abs(_cy(pair[0]) - _cy(pair[1])) > MIRROR_TOL:
        return {}
    xc, notes = (_cx(pair[0]) + _cx(pair[1])) / 2, {}
    for attr in _widths(tok):
        if _verified(tok[attr]) is not None:
            continue
        for w, t in list(tok[attr]):
            if abs(_cx(t) - xc) <= MIRROR_TOL:      # on the centre line: its own mirror
                continue
            twins = [u for x, u in dims if u is not t and round(x, 3) == round(w, 3) and abs(_cy(u) - _cy(t)) <=
                     MIRROR_TOL and abs((_cx(u) + _cx(t)) / 2 - xc) <= MIRROR_TOL]
            if len(twins) != 1:
                continue
            u = twins[0]
            held = [a for a in _widths(tok) if a != attr and any(ln is u for _, ln in tok[a])]
            # the twin must not be the only token of, nor what verifies, the element it was given: else abstain
            rest = {a: [(x, ln) for x, ln in tok[a] if ln is not u] for a in held}
            if any(not rest[a] or _verified(rest[a]) != _verified(tok[a]) for a in held):
                continue
            for a in held:
                tok[a] = [(x, ln) for x, ln in tok[a] if ln is not u]
            tok[attr].append((w, u))
            notes[attr] = f"second reading: mirror copy '{u.text}' about the section centre"
            break
    return notes


def median_closure(tok, dims):
    """Median closure (module notes). Mutates tok; -> {attr: note}."""
    if not {"median_m", "carriageway_m", "paved_shoulder_m"} <= tok.keys():
        return {}
    known = {a: _verified(tok[a]) for a in _widths(tok)}
    hits = []
    for unk in [a for a in known if known[a] is None]:
        must = {"median_m", "carriageway_m", "paved_shoulder_m"} - {unk}
        if any(known[a] is None for a in must):
            continue
        opt = [a for a in known if a not in must | {unk, "median_m"} and known[a] is not None]
        for cand in sorted({round(w, 3) for w, _ in tok[unk]}):
            val = dict(known, **{unk: cand})
            for k in range(1 << len(opt)):
                parts = ["carriageway_m", "paved_shoulder_m"] + [a for i, a in enumerate(opt) if k >> i & 1]
                if unk not in parts + ["median_m"]:
                    parts.append(unk)
                total = 2 * sum(val[a] for a in parts) + val["median_m"]
                hits += [(unk, cand, parts, x, ln) for x, ln in dims
                         if abs(x - total) <= _half_res(ln.text) + 1e-9]
    if len(hits) != 1:
        return {}
    unk, cand, parts, x, o = hits[0]
    if any(tok[a] and all(ln is o for _, ln in tok[a]) for a in _widths(tok) if a != unk):
        return {}      # the overall is the only token of some element: never strip an element's last token; abstain
    for a in _widths(tok):
        tok[a] = [(w, ln) for w, ln in tok[a] if ln is not o]     # the overall dimension is no element
    tok[unk].append((cand, o))
    known[unk] = cand
    expr = " + ".join(f"{known[a]:g}" for a in parts)
    return {unk: f"second reading: overall '{o.text}' = 2 x ({expr}) + {known['median_m']:g}"}


def read_sheet(vis, every):
    """vis: visible lines (values), every: visible + invisible lines (labels). -> (tcs id, id_line, id_ok, tokens,
    notes) where tokens = {attr: [(value, line)]}, notes = {attr: how a second reading was found}."""
    ids = Counter()
    first = {}
    for ln in vis:
        for m in TCS.finditer(ln.text):
            i = tcs_id(m)
            ids[i] += 1
            first.setdefault(i, ln)
    tid = None
    if len(ids) == 1:
        tid = next(iter(ids))
    elif ids:   # several ids: an index sheet unless one id is printed much larger (sheet title)
        big = max((ln for ln in vis if TCS.search(ln.text)), key=lambda l: l.size)
        bigger = [ln for ln in vis if TCS.search(ln.text) and ln.size >= big.size - 0.1]
        if len(bigger) == 1:
            tid = tcs_id(TCS.search(big.text))
    tok, dims = {}, []
    labels = [(k, ln) for ln in every for rx, k in ELEMENTS if rx.search(ln.text)]
    for ln in vis:
        v = dim_value(ln.text)
        if v is not None:
            dims.append((v, ln))
        if v is not None and labels:
            g, k, _ = min(((D.dist(ln.bbox, l2.bbox), k, l2) for k, l2 in labels), key=lambda x: x[0])
            if g <= LABEL_GAP:
                tok.setdefault(f"{k}_m", []).append((v, ln))
        for m in ROW.finditer(ln.text):
            tok.setdefault("row_m", []).append((float(m.group(1)), ln))
        for m in CRUST.finditer(ln.text):
            lay = layer_of(m.group(2)) or layer_of(ln.text)
            if lay:
                tok.setdefault(f"crust_{lay}_mm", []).append((float(m.group(1)), ln))
        for m in CBR.finditer(ln.text):
            tok.setdefault("subgrade_cbr_pct", []).append((float(m.group(1)), ln))
        for m in CAMBER.finditer(ln.text):
            tok.setdefault("camber", []).append((float(m.group(1)), ln))
    # 'MINIMUM PROW' + '30000' style: a dimension next to a ROW label
    row_lab = [ln for ln in every if re.search(r"\bP?ROW\b", ln.text) and not ROW.search(ln.text)]
    for ln in vis:
        v = dim_value(ln.text)
        if v and v >= 10 and any(D.dist(ln.bbox, r.bbox) <= LABEL_GAP for r in row_lab):
            tok.setdefault("row_m", []).append((v, ln))
    cam = tok.pop("camber", [])
    if cam:
        lo, hi = min(v for v, _ in cam), max(v for v, _ in cam)   # ponytail: carriageway = flattest camber
        tok["crossfall_pct"] = [(v, l) for v, l in cam if v == lo]
        if hi != lo:
            tok["shoulder_crossfall_pct"] = [(v, l) for v, l in cam if v == hi]
    notes = mirror_pairs(tok, dims)
    notes.update(median_closure(tok, dims))
    return tid, first.get(tid), ids.get(tid, 0) >= 2, tok, notes


def extract(c, doc, path, pages=None):
    st = {k: 0 for k in ("sheets", "sheets_with_tcs_id", "tcs_id_agreed", "width_facts", "width_agreed",
                         "crust_facts", "crossfall_facts", "row_facts", "facts", "page_timeouts", "not_read")}
    t0 = time.monotonic()
    try:
        pdf = pymupdf.open(path)
    except Exception:
        st["not_read"] = 1
        return st
    try:
        for pno in (pages if pages is not None else range(len(pdf))):
            st["sheets"] += 1
            try:
                with tables.time_cap(20):
                    page = pdf[pno]
                    vis, every = D.text_lines(page), D.text_lines(page, hidden=True)
            except tables.PageTimeout:
                st["page_timeouts"] += 1
                continue
            finally:
                pymupdf.TOOLS.store_shrink(100)
            tid, id_line, id_ok, tok, notes = read_sheet(vis, every)
            kw = dict(page=pno + 1, extractor=EXTRACTOR, struct=tid)
            if tid:
                st["sheets_with_tcs_id"] += 1
                st["tcs_id_agreed"] += id_ok
                st["facts"] += D.emit(c, doc, "tcs_sheet", "tcs_type", tid, line=id_line, agreed=id_ok, **kw)
            for attr, vals in tok.items():
                if not vals:
                    continue
                cnt = Counter(round(v, 3) for v, _ in vals)
                v, n = cnt.most_common(1)[0]
                ok = n >= 2
                why = "tokens_disagree" if len(cnt) > 1 and not ok else "single_token"
                ln = next(l for w, l in vals if round(w, 3) == v)
                unit = "mm" if attr.endswith("_mm") else "%" if attr.endswith("_pct") else "m"
                note = f"{ln.text} [{notes[attr]}]" if ok and attr in notes else None
                st["facts"] += D.emit(c, doc, "tcs_type", attr, v, line=ln, agreed=ok, reason=why, unit=unit, text=note,
                                      **kw)
                group = ("crust_facts" if attr.startswith("crust") else "crossfall_facts" if "crossfall" in attr
                         else "row_facts" if attr == "row_m" else "width_facts")
                st[group] += 1
                if group == "width_facts":
                    st["width_agreed"] += ok
    finally:
        pdf.close()
    st["seconds"] = round(time.monotonic() - t0, 2)
    return st


def summary(st):
    return dict(st, sheets_with_tcs_id_pct=D.pct(st.get("sheets_with_tcs_id", 0), st.get("sheets", 0)))


if __name__ == "__main__":
    sys.exit(D.cli(sys.modules[__name__], "TCS_DRAWINGS"))
