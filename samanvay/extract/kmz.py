"""KMZ alignment reader (T-18): rebuild a continuous alignment from disjoint LineStrings. Stdlib only (zipfile + xml).

Per line placemark, and once more for all line placemarks pooled (CAD exports split one centreline into
tangent / arc / spiral layers): LineStrings are joined end-to-end, nearest endpoints first, in passes with a growing gap
tolerance (5, 10, 20, 50 m; a link never closes a loop); the longest chain over all placemarks is the centreline
candidate. Length = haversine sum along the chain (bridged gaps included). Curves: resample every 10 m, circumradius
of the points 30 m behind / ahead, runs of >= 3 samples with R < 5,000 m; radius = run median. Named points that
parse as chainages ('116+700') are projected on the chain to give chainages (orientation + offset, median).
"""
import math, re, sys, zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from statistics import median

from samanvay import chainage, db

ROLES = {"ALIGNMENT_KMZ"}
EXTRACTOR = "kmz"
TOLS = (5.0, 10.0, 20.0, 50.0)
STEP, CHORD, R_MAX, MIN_RUN = 10.0, 30.0, 5000.0, 3
FIT_M = 50.0   # chainage label points sit up to ~35 m off the centreline in CAD exports
R_EARTH = 6371008.8

FACTS = {
    "alignment.length_m": "length of the longest bridged chain (centreline candidate), m",
    "alignment.start_m / end_m": "design chainage at the chain ends, m (only when chainage points are present)",
    "alignment.placemark": "name of the placemark the chain comes from",
    "alignment.gaps_bridged": "number of endpoint gaps (> 0.5 m) bridged in the chain",
    "alignment.max_gap_m": "largest bridged gap, m",
    "alignment.curve_count": "number of curves detected on the chain",
    "curve.radius_m": "median circumradius of a curve run, m (key_struct 'KMZ-C<n>', key_chainage_m = mid chainage)",
    "curve.start_m / end_m / length_m": "curve run limits (chainage when known, else distance along chain), m",
    "note": "KMZ geometry has no second token: facts carry agreement NULL, confidence 0.8; rules compare them "
            "with Sch A/B length (C33) and the curve report",
}


def hav(a, b):
    (lo1, la1), (lo2, la2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    d = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 2 * R_EARTH * math.asin(math.sqrt(min(1.0, d)))


def read_kml(path):
    """-> (line placemarks [(name, [[(lon, lat), ...], ...])], chainage points [(m, (lon, lat))], placemark count)."""
    with zipfile.ZipFile(path) as z:
        kml = [n for n in z.namelist() if n.lower().endswith(".kml")]
        root = ET.fromstring(z.read(kml[0]))
    ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
    lines, points, n_pm = [], [], 0

    def coords(el):
        out = []
        for c in (el.findtext(f"{ns}coordinates") or "").split():
            p = c.split(",")
            if len(p) >= 2:
                out.append((float(p[0]), float(p[1])))
        return out

    for pm in root.iter(f"{ns}Placemark"):
        n_pm += 1
        name = (pm.findtext(f"{ns}name") or "").strip()
        ls = [v for el in pm.iter(f"{ns}LineString") for v in [coords(el)] if len(v) >= 2]
        if ls:
            lines.append((name, ls))
        for el in pm.iter(f"{ns}Point"):
            ch = chainage.parse(name) if re.fullmatch(r"\s*\d{1,3}\s*\+\s*\d{3}(\.\d+)?\s*", name) else None
            v = coords(el)
            if ch and v:
                points.append((ch.m, v[0]))
    return lines, points, n_pm


class Proj:
    """Local equirectangular metres around a reference latitude (fine for chaining and curvature)."""
    def __init__(self, lat0):
        self.k = math.cos(math.radians(lat0))

    def xy(self, p):
        return (math.radians(p[0]) * R_EARTH * self.k, math.radians(p[1]) * R_EARTH)


def chain(polys, proj):
    """polys: list of [(lon, lat)]. Returns chains as (vertices [(lon, lat)], gaps [m]), longest first."""
    xy = [[proj.xy(p) for p in u] for u in polys]
    parent = list(range(len(polys)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    link = {}   # (unit, end) -> ((unit, end), gap)
    for tol in TOLS:
        free = [(i, e) for i in range(len(polys)) for e in (0, 1) if (i, e) not in link]
        grid = defaultdict(list)
        for i, e in free:
            x, y = xy[i][-e]
            grid[(int(x // tol), int(y // tol))].append((i, e))
        pairs = []
        for i, e in free:
            x, y = xy[i][-e]
            gx, gy = int(x // tol), int(y // tol)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j, f in grid.get((gx + dx, gy + dy), ()):
                        if j > i:
                            d = math.dist((x, y), xy[j][-f])
                            if d <= tol:
                                pairs.append((d, (i, e), (j, f)))
        for d, a, b in sorted(pairs):
            if a not in link and b not in link and find(a[0]) != find(b[0]):
                link[a], link[b] = (b, d), (a, d)
                parent[find(a[0])] = find(b[0])
    out, seen = [], set()
    for i in range(len(polys)):
        for e in (0, 1):
            if i in seen or (i, e) in link:
                continue
            verts, gaps, cur, ent = [], [], i, e   # enter unit cur at end ent
            while True:
                seen.add(cur)
                pts = polys[cur] if ent == 0 else polys[cur][::-1]
                verts += pts
                nxt = link.get((cur, 1 - ent))
                if not nxt:
                    break
                (cur, ent), gap = nxt
                gaps.append(gap)
            out.append((verts, gaps))
    out.sort(key=lambda c: -length(c[0]))
    return out


def length(verts):
    return sum(hav(a, b) for a, b in zip(verts, verts[1:]))


def resample(pts, step=STEP):
    """pts in metres -> points every `step` m along the polyline."""
    out, carry = [pts[0]], 0.0
    for a, b in zip(pts, pts[1:]):
        seg = math.dist(a, b)
        pos = step - carry
        while pos <= seg:
            t = pos / seg
            out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            pos += step
        carry = (carry + seg) % step if seg else carry
    return out


def circumradius(a, b, c):
    ab, bc, ca = math.dist(a, b), math.dist(b, c), math.dist(c, a)
    area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    return math.inf if area2 < 1e-9 else ab * bc * ca / (2 * area2)


def curves(rs, pts, step=STEP):
    """[(start_s, end_s, radius)] along the chain (s in m). Runs come from the 10 m resampling; the radius is the
    median circumradius of ORIGINAL vertex triples (>= 30 m apart) inside the run, because resampled points on a
    polyline that approximates an arc sit inside the circle and bias R by ~10%."""
    k = int(round(CHORD / step))
    rad = [math.inf] * len(rs)
    for i in range(k, len(rs) - k):
        rad[i] = circumradius(rs[i - k], rs[i], rs[i + k])
    cum = [0.0]
    for p, q in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.dist(p, q))
    out, i = [], 0
    while i < len(rad):
        if rad[i] < R_MAX:
            j = i
            while j + 1 < len(rad) and rad[j + 1] < R_MAX:
                j += 1
            if j - i + 1 >= MIN_RUN:
                s0, s1 = i * step, j * step
                vr, lo, hi = [], 0, 0
                for m in range(len(pts)):
                    if not s0 <= cum[m] <= s1:
                        continue
                    while lo + 1 < m and cum[m] - cum[lo + 1] >= CHORD:
                        lo += 1
                    hi = max(hi, m)
                    while hi < len(pts) - 1 and cum[hi] - cum[m] < CHORD:
                        hi += 1
                    if cum[m] - cum[lo] >= CHORD and cum[hi] - cum[m] >= CHORD:
                        vr.append(circumradius(pts[lo], pts[m], pts[hi]))
                vr = [r for r in vr if r < R_MAX]
                out.append((s0, s1, median(vr) if len(vr) >= 3 else median(rad[i:j + 1])))
            i = j + 1
        else:
            i += 1
    return out


def chainage_fit(rs, points, proj):
    """(reverse, offset, n_inliers, median_distance): chainage = offset + s along the (possibly reversed) chain;
    None with < 2 points within FIT_M."""
    hits = []
    for ch, ll in points:
        p = proj.xy(ll)
        d, i = min((math.dist(p, q), i) for i, q in enumerate(rs))
        if d <= FIT_M:
            hits.append((ch, i * STEP, d))
    if len(hits) < 2:
        return None
    hits.sort()
    rev = sum((b[1] - a[1]) for a, b in zip(hits, hits[1:])) < 0
    L = (len(rs) - 1) * STEP
    off = median(ch - ((L - s) if rev else s) for ch, s, _ in hits)
    inl = [d for ch, s, d in hits if abs(ch - off - ((L - s) if rev else s)) <= FIT_M]   # consistent with the fit
    return rev, off, len(inl), median(inl) if inl else FIT_M


def extract(c, doc, path, pages=None):
    st = {"placemarks": 0, "line_placemarks": 0, "linestrings": 0, "chains": 0, "longest_chain_km": 0.0,
          "gaps_bridged": 0, "max_gap_m": 0.0, "curves": 0, "chainage_points": 0, "facts": 0, "not_read": 0}
    try:
        lines, points, st["placemarks"] = read_kml(path)
    except Exception:
        st["not_read"] = 1
        return st
    st["line_placemarks"], st["chainage_points"] = len(lines), len(points)
    st["linestrings"] = sum(len(ls) for _, ls in lines)
    if not lines:
        return st
    proj = Proj(median(p[1] for _, ls in lines for u in ls for p in u[:1]))
    cands = []
    pooled = [("(all line placemarks)", [u for _, ls in lines for u in ls])] if len(lines) > 1 else []
    for name, ls in lines + pooled:
        chains = chain(ls, proj)
        st["chains"] += len(chains) if name != "(all line placemarks)" else 0
        if chains:
            verts, gaps = chains[0]
            rs = resample([proj.xy(p) for p in verts])
            cands.append((name, verts, gaps, rs, chainage_fit(rs, points, proj)))
    # centreline = among chains carrying >= half the best inlier count of chainage points, the one closest to them
    # (5 m bins), then more points, then SHORTER (a pooled chain running on into a ROW line has the same points);
    # with no chainage points at all: the longest chain
    top = max((c[4][2] for c in cands if c[4]), default=0)
    best = max(cands, key=lambda c: (c[4][2] >= top / 2, -round(c[4][3] / 5), c[4][2], -length(c[1]))
               if c[4] else (False, 0, 0, length(c[1])))
    best = (None, *best)
    _, name, verts, gaps, rs, fit = best
    L = length(verts)
    real_gaps = [g for g in gaps if g > 0.5]
    st.update(longest_chain_km=round(L / 1000, 3), gaps_bridged=len(real_gaps),
              max_gap_m=round(max(real_gaps, default=0.0), 1))
    pts = [proj.xy(p) for p in verts]
    if fit and fit[0]:
        rs, pts = rs[::-1], pts[::-1]
    off = fit[1] if fit else None
    cv = curves(rs, pts)
    st["curves"] = len(cv)
    kw = dict(extractor=EXTRACTOR, source_role=doc["role"], confidence=0.8, text=name[:200])
    facts = [("alignment", "length_m", round(L, 1), "m", None, None), ("alignment", "placemark", name, None, None, None),
             ("alignment", "gaps_bridged", len(real_gaps), None, None, None),
             ("alignment", "max_gap_m", st["max_gap_m"], "m", None, None),
             ("alignment", "curve_count", len(cv), None, None, None)]
    if off is not None:
        facts += [("alignment", "start_m", round(off), "m", round(off), None),
                  ("alignment", "end_m", round(off + L), "m", round(off + L), None)]
    for n, (s0, s1, r) in enumerate(cv, 1):
        a, b = (off + s0, off + s1) if off is not None else (s0, s1)
        mid = round((a + b) / 2) if off is not None else None
        for attr, v in (("radius_m", round(r, 1)), ("start_m", round(a)), ("end_m", round(b)), ("length_m", round(b - a))):
            facts.append(("curve", attr, v, "m", mid, f"KMZ-C{n}"))
    for ent, attr, v, unit, ch, key in facts:
        db.add_fact(c, doc["id"], ent, attr, v, unit=unit, chainage_m=ch, struct=key, **kw)
    st["facts"] = len(facts)
    return st


def main(argv=None):
    import argparse
    from samanvay.agg import evaluate, fmt
    ap = argparse.ArgumentParser(prog="samanvay.extract.kmz")
    ap.add_argument("--kmz", required=True)
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--expect", action="append", default=[])
    ns = ap.parse_args(argv)
    c = db.connect(":memory:")
    doc = c.execute("SELECT * FROM document WHERE id=?",
                    (db.insert_document(c, sha256="-", rel_path="input", role="ALIGNMENT_KMZ"),)).fetchone()
    st = extract(c, doc, ns.kmz)
    for k, v in st.items():
        print(f"{k}={fmt(v)}")
    if not ns.summary:
        for f in db.facts_for(c):
            print(f["entity"], f["key_struct"], f["attribute"], f["value"], f["key_chainage_m"], sep="\t")
    failed = evaluate(st, ns.expect)
    for f in failed:
        print(f"EXPECT FAILED: {f}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
