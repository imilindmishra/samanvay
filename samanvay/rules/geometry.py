"""Geometry and cross-section rules (T-24): C09 radius, C10 Table D1, C11 superelevation, C12 gradient,
C15 cross-section widths, C17 ROW, C13 vertical curve length, C35 transition length. API: samanvay/rules/engine.py.

Curves: one record per curve, curve report first; a P&P curve box (HIP) or KMZ curve run is used only where
no higher-priority curve covers its chainage (no double reporting). Drawing values with a `not_verifiable`
companion (two-token rule) are never compared; the reason is quoted. KMZ radii (geometry fit, confidence
0.8) are never Critical.
Terrain: Schedule D `param.terrain`; else plain/rolling inferred when a stated design speed exceeds the
mountainous ruling speed (register R003); else NOT_VERIFIABLE.
Formula coefficients (e = V^2/(225R), transition formulae, vertical curve minima) are parsed from the register rows.
"""
import re
from collections import defaultdict

from samanvay.chainage import format_ch
from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, passed

NAMES = {"CURVE_REPORT": "curve report", "PLAN_PROFILE": "plan & profile", "ALIGNMENT_KMZ": "KMZ alignment"}
SIDE = {"CURVE_REPORT": "curve_report", "PLAN_PROFILE": "plan_profile", "ALIGNMENT_KMZ": "kmz"}


def _groups(ctx, entity, role):
    """{key_struct: ({attribute: first fact}, {attribute: not-verifiable reason})}"""
    g = {}
    for f in ctx.facts(entity, None, role):
        if f["key_struct"] is None:
            continue
        fs, why = g.setdefault(f["key_struct"], ({}, {}))
        if f["attribute"] == "not_verifiable":
            attr, _, reason = str(f["value"]).partition(":")
            why.setdefault(attr, reason or "not verified")
        else:
            fs.setdefault(f["attribute"], f)
    return g


def _row_unread(rec):
    """Reason when the source row of this curve could not be read at all (curve.not_verifiable 'row:...'), else None.
    C09 abstains once for such a row; C10, C11 and C35 skip it (one line for the officer, not four)."""
    if "row" not in rec["why"]:
        return None
    f = rec["f"].get("radius_m")
    at = f" ({f['sheet']}!{f['cell']})" if f is not None and f["sheet"] else ""
    return (f"{NAMES.get(rec['role'], rec['role'])} row at Ch. {format_ch(rec['ch'])}{at} not readable: its cells are "
            f"formulas without a value saved in the file ({rec['why']['row'][:80]}); radius, design speed, "
            f"superelevation and transition of this curve are not checked (C09, C10, C11, C35)")


def _val(ctx, rec, attr):
    """(number, fact) when stated and verified, else (None, reason)."""
    if attr in rec["why"]:
        return None, f"{attr} on the {NAMES.get(rec['role'], rec['role'])} not verifiable: {rec['why'][attr]}"
    f = rec["f"].get(attr)
    v = ctx.num(f) if f is not None else None
    return (v, f) if v is not None else (None, f"{attr} not stated")


def curves(ctx, tol=50):
    out = []
    for role in NAMES:
        for key, (fs, why) in _groups(ctx, "curve", role).items():
            ch = next(iter(fs.values()))["key_chainage_m"] if fs else None
            if ch is None:
                continue
            s, e = ctx.num(fs.get("start_m")), ctx.num(fs.get("end_m"))
            s, e = (ch if s is None else s), (ch if e is None else e)
            if any(o["role"] != role and o["s"] - tol <= ch <= o["e"] + tol for o in out):
                continue
            out.append({"key": key, "role": role, "ch": int(ch), "s": min(s, e), "e": max(s, e), "f": fs, "why": why})
    return sorted(out, key=lambda c: (c["ch"], c["key"]))


def _terrain(ctx):
    """(hilly: bool, label) or NotVerifiable."""
    for f in ctx.facts("param", "terrain"):
        t = str(f["value"]).lower()
        hill, plain = bool(re.search(r"mountain|steep|hill", t)), bool(re.search(r"plain|rolling", t))
        if hill and plain:
            raise NotVerifiable(f"mixed terrain stated ('{f['value']}'); section-wise terrain is not extracted")
        if hill or plain:
            return hill, ("mountainous/steep" if hill else "plain/rolling")
    hill_ruling = ctx.param("speed_ruling_hilly_kmh")
    speeds = [ctx.num(f) for f in ctx.facts("param", "design_speed_kmph", "SCHEDULE_D")
              + ctx.facts("curve", "design_speed_kmph", "CURVE_REPORT")]
    top = max((s for s in speeds if s), default=None)
    if top is not None and top > hill_ruling:
        return False, "plain/rolling, inferred from the design speed"
    raise NotVerifiable("terrain not stated in Schedule D and not inferable from a design speed")


def _ruling(ctx, hilly):
    from samanvay.rules.consistency import MODES, tag_of
    tags = MODES[("design_speed", "design_speed")][1]
    for f in ctx.facts("param", "design_speed_kmph", "SCHEDULE_D"):
        if ctx.num(f) and not tag_of(f, tags, ctx.num(f)):   # 'restricted to 80', 'at least 80' are not the ruling speed
            return ctx.num(f), f"Schedule D design speed {ctx.num(f):g} km/h", f["id"]
    v = ctx.param("speed_ruling_hilly_kmh" if hilly else "speed_ruling_plain_kmh")
    return v, f"ruling design speed {v:g} km/h for the terrain", None


def _need_curves(ctx):
    cv = curves(ctx)
    if not cv:
        raise NotVerifiable("missing input: curve (curve report, P&P curve boxes or KMZ)")
    return cv


def _stretch_speed(ctx, ch):
    """(speed km/h, fact) of a Schedule D speed-restricted stretch (from..to) containing chainage ch, else None."""
    rows = defaultdict(dict)
    for f in ctx.facts("speed_restriction", None, "SCHEDULE_D"):
        rows[f["extract_id"]][f["attribute"]] = f
    for r in rows.values():
        a, b, v = (ctx.num(r.get(k)) if r.get(k) else None for k in ("from_m", "to_m", "speed_kmph"))
        if None not in (a, b, v) and min(a, b) <= ch <= max(a, b):
            return v, r["speed_kmph"]
    return None


def c09_radius(ctx):
    hilly, terrain = _terrain(ctx)
    t = "hilly" if hilly else "plain"
    des, ab = ctx.param(f"radius_desirable_{t}_m"), ctx.param(f"radius_absolute_{t}_m")
    cl = ["R027", "R028"] if hilly else ["R025", "R026"]
    for cv in _need_curves(ctx):
        kw = {"key": f"curve_radius:{cv['key']}", "chainage_m": cv["ch"], "clauses": cl}
        if _row_unread(cv):
            yield not_verifiable(_row_unread(cv), evidence=[f["id"] for f in cv["f"].values()], **kw)
            continue
        r, f = _val(ctx, cv, "radius_m")
        if r is None:
            yield not_verifiable(f, **kw)
            continue
        if r >= des:
            yield passed(evidence=[f["id"]], **kw)
            continue
        below_abs = r < ab
        dev = ctx.deviation("design_speed", cv["ch"])   # Sch D speed-restricted stretch
        if dev is not None and not below_abs:
            yield passed(f"radius {r:g} m is below the desirable {des:g} m inside a Schedule D speed-restricted "
                         f"stretch", evidence=[f["id"], (dev["id"], "deviation")], **kw)
            continue
        spd = _stretch_speed(ctx, cv["ch"]) if below_abs else None
        if spd is not None:   # the stretch's own speed sets the minimum: R = V^2 / (127 (e + f))
            v, sf = spd
            rmin = v ** 2 / (127 * (ctx.param("e_max_pct") / 100 + ctx.param("side_friction")))
            kw["clauses"] = cl + ["R023", "R494", "R495"]
            if r >= rmin - 0.5:
                yield passed(f"radius {r:g} m meets the {rmin:.0f} m minimum for the {v:g} km/h speed-restricted "
                             f"stretch of Schedule D", evidence=[f["id"], (sf["id"], "deviation")], **kw)
                continue
            yield finding(f"Curve at Ch. {format_ch(cv['ch'])} ({NAMES[cv['role']]}): radius {r:g} m is below the "
                          f"{rmin:.0f} m minimum for the {v:g} km/h speed-restricted stretch of Schedule D",
                          observed=f"R = {r:g} m", required=f">= {rmin:.0f} m (V = {v:g} km/h, e = "
                          f"{ctx.param('e_max_pct'):g} %, f = {ctx.param('side_friction'):g})",
                          evidence=[(f["id"], SIDE[cv["role"]]), (sf["id"], "deviation")], severity="Major",
                          confidence=f["confidence"] or 1.0, **kw)
            continue
        need, what = (ab, "absolute") if below_abs else (des, "desirable")
        sev = "Critical" if below_abs and cv["role"] != "ALIGNMENT_KMZ" and dev is None else "Major"
        note = (" lies in a Schedule D speed-restricted stretch, but no radius deviation is listed" if dev is not None
                else " is not listed as a Schedule D deviation")
        ev = [(f["id"], SIDE[cv["role"]])] + ([(dev["id"], "deviation")] if dev is not None else [])
        yield finding(f"Curve at Ch. {format_ch(cv['ch'])} ({NAMES[cv['role']]}): radius {r:g} m is below the {what} "
                      f"minimum {need:g} m ({terrain}) and{note}",
                      observed=f"R = {r:g} m", required=f">= {need:g} m ({what} minimum, {terrain})",
                      evidence=ev, severity=sev, confidence=f["confidence"] or 1.0, **kw)


def _by_ch(rows):
    g = defaultdict(dict)
    for f in rows:
        if f["key_chainage_m"] is not None:
            g[f["key_chainage_m"]].setdefault(f["attribute"], f)
    return g


def c10_speed_restricted_curves(ctx):
    tol = ctx.param("match_tol_m")
    hilly, _ = _terrain(ctx)
    ruling, rdesc, rid = _ruling(ctx, hilly)
    d1 = []
    for ch, fs in sorted(_by_ch(ctx.facts("speed_restriction", None, "SCHEDULE_D")).items()):
        s = ctx.num(fs.get("from_m"))
        s = ch if s is None else s
        e = ctx.num(fs.get("to_m"))
        d1.append({"ch": ch, "s": s, "e": s if e is None else e, "v": ctx.num(fs.get("speed_kmph")), "f": fs,
                   "id": next(iter(fs.values()))["id"]})
    cvs = [c for c in curves(ctx, tol) if c["role"] != "ALIGNMENT_KMZ" and not _row_unread(c)]   # KMZ: no speed
    if not d1 and not cvs:
        raise NotVerifiable("missing input: Schedule D Table D1 and curve design speeds")
    rul_ev = [(rid, "schedule_d")] if rid else []
    for d in d1:
        key = f"speed_restricted_curve:D1@{d['ch']}"
        inside = [c for c in cvs if d["s"] - tol <= (c["s"] + c["e"]) / 2 <= d["e"] + tol]
        ev = [(d["id"], "schedule_d")] + rul_ev + [(c["f"]["design_speed_kmph"]["id"], SIDE[c["role"]])
                                                   for c in inside if "design_speed_kmph" in c["f"]]
        if d["v"] is None:
            yield not_verifiable("Table D1 row without a readable speed", key=key, chainage_m=d["ch"], evidence=ev)
        elif d["v"] >= ruling:
            yield finding(f"Table D1 lists Ch. {format_ch(d['s'])} to {format_ch(d['e'])} as speed-restricted at "
                          f"{d['v']:g} km/h, which is not below the {rdesc}", observed=f"Table D1: {d['v']:g} km/h",
                          required=f"< {ruling:g} km/h for a speed-restricted stretch", key=key, chainage_m=d["ch"],
                          evidence=ev)
        else:
            yield passed(key=key, chainage_m=d["ch"], evidence=ev)
    for c in cvs:
        key, ch = f"speed_restricted_curve:{c['key']}", c["ch"]
        v, f = _val(ctx, c, "design_speed_kmph")
        if v is None:
            yield not_verifiable(f, key=key, chainage_m=ch)
            continue
        mid = (c["s"] + c["e"]) / 2
        d = next((d for d in d1 if d["s"] - tol <= mid <= d["e"] + tol), None)
        ev = [(f["id"], SIDE[c["role"]])]
        if d is None:
            if v < ruling:
                yield finding(f"Curve at Ch. {format_ch(ch)} ({NAMES[c['role']]}) is designed for {v:g} km/h, below the "
                              f"{rdesc}, but no Schedule D Table D1 stretch covers it",
                              observed=f"{NAMES[c['role']]}: {v:g} km/h; Table D1: none",
                              required=f"listed in Table D1 or designed for {ruling:g} km/h", key=key, chainage_m=ch,
                              evidence=ev + rul_ev)
            else:
                yield passed(key=key, chainage_m=ch, evidence=ev)
            continue
        ev.append((d["id"], "schedule_d"))
        if d["v"] is not None and v > d["v"]:
            yield finding(f"Curve at Ch. {format_ch(ch)}: {NAMES[c['role']]} design speed {v:g} km/h but Schedule D "
                          f"Table D1 restricts the stretch to {d['v']:g} km/h", observed=f"{NAMES[c['role']]}: {v:g} km/h",
                          required=f"Table D1: {d['v']:g} km/h", key=key, chainage_m=ch, evidence=ev)
        else:
            yield passed(key=key, chainage_m=ch, evidence=ev)
        rd, r = ctx.num(d["f"].get("radius_m")), _val(ctx, c, "radius_m")[0]
        if rd is not None and r is not None and abs(c["s"] - d["s"]) <= tol and abs(r - rd) > 1:
            yield finding(f"Curve at Ch. {format_ch(ch)}: radius {r:g} m in the {NAMES[c['role']]} but {rd:g} m in "
                          f"Schedule D Table D1", observed=f"{NAMES[c['role']]}: {r:g} m", required=f"Table D1: {rd:g} m",
                          key=f"{key}:radius", chainage_m=ch, evidence=[(c["f"]["radius_m"]["id"], SIDE[c["role"]]),
                                                                     (d["f"]["radius_m"]["id"], "schedule_d")])


def no_super_radius(ctx, v):
    """Radius above which a curve at v km/h needs neither superelevation nor a transition (IRC:73-2023 Table 6.4,
    register R496): the row for the smallest tabulated speed >= v; None above the table."""
    rows = sorted((float(a), float(b)) for a, b in re.findall(r"(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)",
                                                              ctx.clause("R496")["value"]))
    return next((r for s, r in rows if s >= v), None)


def _blank(ctx, c, what, reason, v, r, key):
    """Outcome for a curve whose `what` cell is blank: PASS when the radius needs none, else NOT_VERIFIABLE."""
    lim = None if r is None else no_super_radius(ctx, v)
    kw = {"key": key, "chainage_m": c["ch"]}
    if lim is not None and r >= lim:
        return passed(f"{what} not stated; none is required: R = {r:g} m is above {lim:g} m for {v:g} km/h "
                      f"(IRC:73-2023 Table 6.4)", evidence=[c["f"]["radius_m"]["id"]], clauses=["R496"], **kw)
    if lim is not None:
        reason = f"{what} not stated, but R = {r:g} m is below {lim:g} m for {v:g} km/h, so one is required"
    return not_verifiable(reason, **kw)


def c11_superelevation(ctx):
    hilly, _ = _terrain(ctx)
    des = ctx.param("radius_desirable_hilly_m" if hilly else "radius_desirable_plain_m")
    rcl = "R027" if hilly else "R025"
    lo, hi, tol = ctx.param("e_max_below_desirable_pct"), ctx.param("e_max_above_desirable_pct"), ctx.param("e_tol_pct")
    m = re.search(r"V\^2\s*/\s*\((\d+(?:\.\d+)?)\s*R\)", ctx.clause("R489")["value"])
    k = float(m.group(1)) if m else None
    ruling = _ruling(ctx, hilly)[0]
    for c in _need_curves(ctx):
        if c["role"] == "ALIGNMENT_KMZ" or _row_unread(c):   # unread row: C09 reports it once
            continue
        key, ch = f"superelevation:{c['key']}", c["ch"]
        (e, fe), (r, fr) = _val(ctx, c, "superelevation_pct"), _val(ctx, c, "radius_m")
        if e is None and r is not None and "superelevation_pct" not in c["why"]:
            yield _blank(ctx, c, "superelevation", fe, _val(ctx, c, "design_speed_kmph")[0] or ruling, r, key)
            continue
        if e is None or r is None:
            yield not_verifiable(fe if e is None else fr, key=key, chainage_m=ch)
            continue
        cap, cid = (lo, "R023") if r < des else (hi, "R024")
        ev = [(fe["id"], SIDE[c["role"]]), (fr["id"], SIDE[c["role"]])]
        if e > cap + 1e-9:
            yield finding(f"Curve at Ch. {format_ch(ch)} ({NAMES[c['role']]}): superelevation {e:g} % exceeds the "
                          f"{cap:g} % maximum for a radius of {r:g} m", observed=f"e = {e:g} % (R = {r:g} m)",
                          required=f"<= {cap:g} %", key=key, chainage_m=ch, evidence=ev, clauses=[cid, rcl])
            continue
        v = _val(ctx, c, "design_speed_kmph")[0] or ruling
        need = None if k is None else min(cap, 100.0 * v * v / (k * r))
        if need is not None and e < need - tol:
            yield finding(f"Curve at Ch. {format_ch(ch)} ({NAMES[c['role']]}): superelevation {e:g} % is below "
                          f"e = V^2/({k:g}R) = {need:.1f} % (capped at {cap:g} %) for {v:g} km/h and R = {r:g} m",
                          observed=f"e = {e:g} %", required=f">= {need:.1f} %", key=f"{key}:formula", chainage_m=ch,
                          evidence=ev, severity="Minor", clauses=[cid, rcl, "R489"])
        else:
            yield passed(key=key, chainage_m=ch, evidence=ev, clauses=[cid, rcl])


def c12_gradient(ctx):
    hilly, terrain = _terrain(ctx)
    t = "mountain" if hilly else "plain"
    rul, lim = ctx.param(f"gradient_ruling_{t}_pct"), ctx.param(f"gradient_limiting_{t}_pct")
    cl = ["R040"] if hilly else ["R038", "R039"]
    grades = []
    for role, ent in (("CURVE_REPORT", "gradient"), ("PLAN_PROFILE", "grade")):
        for key, (fs, why) in sorted(_groups(ctx, ent, role).items()):
            ch = next(iter(fs.values()))["key_chainage_m"] if fs else None
            if ch is None or any(o["role"] != role and o["s"] <= ch < o["e"] for o in grades):
                continue
            e = ctx.num(fs.get("to_m"))
            grades.append({"key": key, "role": role, "ch": int(ch), "s": ch, "e": ch if e is None else e,
                           "f": fs, "why": why})
    if not grades:
        raise NotVerifiable("missing input: gradient (curve report or P&P grade labels)")
    for g in grades:
        kw = {"key": f"gradient:{g['key']}", "chainage_m": g["ch"], "clauses": cl}
        v, f = _val(ctx, g, "grade_pct")
        if v is None:
            yield not_verifiable(f, **kw)
            continue
        a, ev = abs(v), [(f["id"], SIDE[g["role"]])]
        span = f"Ch. {format_ch(g['s'])} to {format_ch(g['e'])}" if g["e"] != g["s"] else f"Ch. {format_ch(g['s'])}"
        if a > lim + 1e-9:
            yield finding(f"Grade {v:g} % ({span}, {NAMES[g['role']]}) exceeds the limiting gradient {lim:g} % "
                          f"({terrain})", observed=f"{v:g} %", required=f"<= {lim:g} % (limiting)", evidence=ev, **kw)
        elif a > rul + 1e-9:
            yield finding(f"Grade {v:g} % ({span}, {NAMES[g['role']]}) exceeds the ruling gradient {rul:g} % "
                          f"({terrain}); the limiting gradient is allowed only on short lengths in difficult situations",
                          observed=f"{v:g} %", required=f"<= {rul:g} % (ruling)", evidence=ev, severity="Minor", **kw)
        else:
            yield passed(evidence=ev, **kw)


WORDS = {"paved_shoulder_m": "paved", "earthen_shoulder_m": "earthen", "median_m": "median",
         "service_road_m": "service", "carriageway_m": "carriageway", "lane_width_m": "lane"}


def _lanes(ctx):
    for role in ("SCHEDULE_D", "SCHEDULE_B"):
        for f in ctx.facts("param", "lanes", role):
            if ctx.num(f):
                return int(ctx.num(f))
    return None


NOUN = {"paved_shoulder_m": "paved\\s*shoulder", "earthen_shoulder_m": "earthen\\s*shoulder", "median_m": "median",
        "service_road_m": "(?:service|slip)\\s*road", "carriageway_m": "carriageway", "lane_width_m": "lane"}


def _sch_b_states(ctx, attr, v):
    """The Schedule B page.text fact whose text gives this element this width ('earthen shoulder of 1.0m'), or None."""
    nums = "|".join(sorted({re.escape(f"{v:g}"), re.escape(f"{v:.1f}"), re.escape(f"{v:.2f}")}))
    rx = re.compile(rf"(?is)\b{NOUN[attr]}[^.;]{{0,120}}?(?<![\d.])(?:{nums})\s*(?:m\b|metre)|"
                    rf"\b{NOUN[attr]}[^.;]{{0,120}}?(?<![\d.]){round(v * 1000)}\s*mm")
    return next((f for f in ctx.facts("page", "text", "SCHEDULE_B") if rx.search(str(f["value"] or ""))), None)


def _vs_deviation(dev, p, label, v, need, tol, ev, **kw):
    """A width below the IRC minimum that a Schedule D deviation covers, against the value the deviation itself
    permits (p; None when the entry states no value, and treated so when p is not below the IRC minimum).
    Narrower than permitted -> FINDING, Advisory only: the permitted value is read from free deviation text, and
    phrasings remain (ranges without a cue word, "X and Y respectively", limits like "lesser than") where it can be
    the wrong number, so the officer is asked to check rather than told the TCS is wrong."""
    cl = f" (cl. {dev['key_struct']})" if dev["key_struct"] else ""
    ev = ev + [(dev["id"], "deviation")]
    head = f"{label} {v:g} m below {need:g} m covered by Schedule D deviation{cl}"
    if p is None or p >= need - tol:   # a value at/above the code minimum is not a reduced width: likely the standard
        why = "" if p is None else f" (the {p:g} m it states is not below the IRC minimum)"
        return passed(f"{head}; the deviation states no value to compare the width with{why}", evidence=ev, **kw)
    if v < p - tol:
        return finding(f"{label} {v:g} m is below the {p:g} m the Schedule D deviation{cl} appears to permit "
                       f"(IRC minimum {need:g} m); the value is read from the deviation text: check it",
                       observed=f"{v:g} m", required=f">= {p:g} m (Schedule D deviation{cl}, as read)",
                       severity="Advisory", evidence=ev, **kw)
    if v <= p + tol:
        return passed(f"{head}: equals the {p:g} m the deviation permits", evidence=ev, **kw)
    return passed(f"{head}: wider than the {p:g} m the deviation permits", evidence=ev, **kw)


def c15_cross_section_widths(ctx):
    p, tol = ctx.params, ctx.params["width_tol_m"]
    desc = {f["key_struct"]: str(f["value"]).lower() for f in ctx.facts("tcs_type", "description")}
    tcs_lanes = {f["key_struct"]: int(ctx.num(f)) for f in ctx.facts("tcs_type", "lanes") if ctx.num(f)}
    proj_lanes = _lanes(ctx)
    # a type drawn on several sheets: the narrowest verified width of any sheet is the one checked
    narrowest = {}
    for f in ctx.facts("tcs_type", None, "TCS_DRAWINGS"):
        if f["key_struct"] and f["attribute"] in WORDS and ctx.num(f) is not None and f["agreement"] == 1:
            k = (f["key_struct"], f["attribute"])
            if k not in narrowest or ctx.num(f) < ctx.num(narrowest[k]):
                narrowest[k] = f
    items = []
    for t, (fs, why) in sorted(_groups(ctx, "tcs_type", "TCS_DRAWINGS").items()):
        fs, why = dict(fs), dict(why)
        for (kt, attr), f in narrowest.items():
            if kt == t:
                fs[attr] = f
                why.pop(attr, None)
        items.append((t, "TCS_DRAWINGS", fs, why))
    sd = {f["attribute"]: f for f in ctx.facts("param", None, "SCHEDULE_D") if f["attribute"] in WORDS}
    permitted = defaultdict(dict)       # extract id of a Sch D deviation row -> {element: width it permits}
    for f in ctx.facts("deviation_value"):
        permitted[f["extract_id"]][f["attribute"]] = ctx.num(f)
    if sd:
        items.append(("Schedule D", "SCHEDULE_D", sd, {}))
    if not items:
        raise NotVerifiable("missing input: cross-section widths (TCS drawings or Schedule D parameters)")
    for t, role, fs, why in items:
        base = re.sub(r"(?<=\d)[A-Z]$", "", t)    # variant sheet TCS-21A: a schedule naming only TCS-21 covers it
        d = desc.get(t, desc.get(base, ""))
        builtup = "built" in d
        lanes = tcs_lanes.get(t, tcs_lanes.get(base, proj_lanes))
        checks = [("paved_shoulder_m", p["paved_shoulder_m"], "R014", "paved shoulder"),
                  ("service_road_m", p["service_road_open_m"], "R048", "service road carriageway"),
                  ("lane_width_m", p["lane_m"], "R006", "lane width")]
        if not builtup:
            checks.append(("earthen_shoulder_m", p["earthen_shoulder_m"], "R015", "earthen shoulder"))
        checks.append(("median_m",) + ((p["median_raised_builtup_m"], "R009", "median (built-up)") if builtup else
                                       (p["median_depressed_open_m"], "R008", "depressed median") if "depress" in d else
                                       (p["median_raised_open_m"], "R007", "raised median")))
        if lanes:
            per_cw = lanes // 2 if lanes >= 4 else lanes
            checks.append(("carriageway_m", p["lane_m"] * per_cw, "R006", f"carriageway ({per_cw} lanes)"))
        # TCS-scoped deviations, then whole-project ones (the engine would otherwise apply those element-blind)
        devs = (ctx.facts("deviation", f"cross_section:{t}") or ctx.facts("deviation", f"cross_section:{base}")) + [
            x for x in ctx.facts("deviation", "cross_section") if x["key_chainage_m"] is None]
        refs = ctx.facts("deviation_ref", "cross_section")   # Sch D entries deferring widths to the TCS
        for attr, need, cid, label in checks:
            if attr not in fs and attr not in why:
                continue
            kw = {"key": f"cross_section_width:{t}:{attr[:-2]}", "clauses": [cid], "deviation_checked": True}
            if attr in why:
                yield not_verifiable(f"{label} of {t} on the TCS drawing not verifiable: {why[attr]}",
                                     evidence=[fs[attr]["id"]] if attr in fs else [], **kw)
                continue
            v, f = ctx.num(fs[attr]), fs[attr]
            if v is None:
                continue
            if v >= need - tol:
                yield passed(evidence=[f["id"]], **kw)
                continue
            dev = next((x for x in devs if WORDS[attr] in str(x["value"]).lower()
                        or not any(w in str(x["value"]).lower() for w in WORDS.values())), None)
            # a deferral naming this element ("paved shoulder width as per TCS") lists it as a deviation
            dev = dev or next((x for x in refs if WORDS[attr] in str(x["value"]).lower()), None)
            generic = next((x for x in refs if not any(w in str(x["value"]).lower() for w in WORDS.values())), None)
            if dev is not None:
                yield _vs_deviation(dev, permitted[dev["extract_id"]].get(attr), f"{t}: {label}", v, need, tol,
                                    [(f["id"], role.lower())], **kw)
                continue
            stated = _sch_b_states(ctx, attr, v) if generic is not None else None
            if stated is not None:     # Sch D defers to Schedule B, and Schedule B itself specifies this width
                yield passed(f"{label} {v:g} m: Schedule B p.{stated['page']} specifies it and Schedule D defers cross "
                             f"sections to Schedule B", evidence=[f["id"], (stated["id"], "schedule_b"),
                                                                    (generic["id"], "deviation")], **kw)
                continue
            if generic is not None:   # only a blanket "cross sections as per Schedule B": flag for the officer
                cl = f"cl. {generic['key_struct']} " if generic["key_struct"] else ""
                yield finding(f"{t}: {label} {v:g} m is below the IRC:SP:84 minimum {need:g} m; Schedule D {cl}defers "
                              f"cross sections to the TCS in general but does not list this {label} as a deviation",
                              observed=f"{v:g} m", required=f">= {need:g} m or a listed deviation", severity="Advisory",
                              evidence=[(f["id"], role.lower()), (generic["id"], "deviation")], **kw)
                continue
            yield finding(f"{t}: {label} {v:g} m is below the IRC:SP:84 minimum {need:g} m and no Schedule D deviation "
                          f"lists it", observed=f"{v:g} m", required=f">= {need:g} m", evidence=[(f["id"], role.lower())],
                          **kw)


ROW_TOL_M = 0.05   # internal: ROW equal to the deviation's value within this


def c17_row_width(ctx):
    need = ctx.param("row_min_m")
    items = []
    for ch, fs in sorted(_by_ch(ctx.facts("existing_row", None, "SCHEDULE_A")).items()):
        if "proposed_row_m" in fs:
            to = ctx.num(fs.get("to_m"))
            items.append((f"SCHEDULE_A@{ch}", ch, fs["proposed_row_m"], "Schedule A proposed ROW", to))
    for t, (fs, why) in sorted(_groups(ctx, "tcs_type", "TCS_DRAWINGS").items()):
        if "row_m" in fs and "row_m" not in why:      # single-token ROW labels are not compared
            items.append((f"TCS_DRAWINGS:{t}", None, fs["row_m"], f"TCS drawing {t} ROW", None))
        elif "row_m" in why:
            ctx.examined += 1
    for role, ent, attr in (("SCHEDULE_D", "param", "row_m"), ("SCHEDULE_B", "row_width", "width_m")):
        for f in ctx.facts(ent, attr, role)[:1]:
            items.append((role, None, f, f"{role.replace('_', ' ').title()} ROW", None))
    if not items:
        raise NotVerifiable("TCS drawing ROW labels read from a single token only; no other proposed ROW stated"
                            if ctx.examined else "missing input: proposed ROW width (Schedule A Annex-II, TCS "
                            "drawings, Schedule B/D)")
    for ident, ch, f, label, to in items:
        v, kw = ctx.num(f), {"key": f"row_width:{ident}", "chainage_m": ch, "deviation_checked": True}
        dev = ctx.deviation("row", ch) if v is not None and v < need else None
        if v is None:
            yield not_verifiable(f"{label} not numeric", evidence=[f["id"]], **kw)
        elif dev is not None:
            yield _vs_deviation(dev, dev["permitted"].get("row_m"), label, v, need, ROW_TOL_M,
                                [(f["id"], f["source_role"].lower())], **kw)
        elif v < need:
            where = f" from Ch. {format_ch(ch)}" + (f" to {format_ch(int(to))}" if to else "") if ch is not None else ""
            yield finding(f"{label}{where} is {v:g} m, below the minimum {need:g} m, and no Schedule D deviation lists it",
                          observed=f"{v:g} m", required=f">= {need:g} m", evidence=[(f["id"], f["source_role"].lower())],
                          **kw)
        else:
            yield passed(evidence=[f["id"]], **kw)


def c13_vertical_curve_length(ctx):
    row = ctx.clause("R125")
    mins = {int(s): float(l) for l, s in re.findall(r"(\d+(?:\.\d+)?)\s*@\s*(\d+)", row["value"])}
    m = re.search(r"<=\s*([\d./]+)\s*%", row["applicability"] or "")
    flat = dict(zip(mins, (float(x) for x in m.group(1).split("/")))) if m else {}
    if not mins:
        raise NotVerifiable("register R125 has no readable minimum lengths")
    hilly = _terrain(ctx)[0] if ctx.facts("param", "terrain") else False
    ruling = None
    vcs = _groups(ctx, "vcurve", "CURVE_REPORT")
    if not vcs:
        raise NotVerifiable("missing input: vcurve (curve report)")
    for key, (fs, why) in sorted(vcs.items(), key=lambda kv: next(iter(kv[1][0].values()))["key_chainage_m"] or 0):
        rec = {"f": fs, "why": why, "role": "CURVE_REPORT"}
        ch = next(iter(fs.values()))["key_chainage_m"]
        kw = {"key": f"vertical_curve:{key}", "chainage_m": ch}
        length, fl = _val(ctx, rec, "length_m")
        if length is None:
            if "grade_in_pct" in fs and "grade_out_pct" in fs:   # end PVIs have one grade only: nothing to check
                yield not_verifiable(fl, **kw)
            continue
        v = _val(ctx, rec, "design_speed_kmph")[0]
        if v is None:
            ruling = ruling or _ruling(ctx, hilly)[0]
            v = ruling
        need = mins.get(int(v))
        if need is None:
            yield not_verifiable(f"no tabulated minimum vertical curve length for {v:g} km/h", evidence=[fl["id"]], **kw)
            continue
        gi, go = ctx.num(fs.get("grade_in_pct")), ctx.num(fs.get("grade_out_pct"))
        if gi is not None and go is not None and abs(gi - go) <= flat.get(int(v), -1):
            yield passed("grade change small enough that no vertical curve is required", evidence=[fl["id"]], **kw)
        elif length < need:
            yield finding(f"Vertical curve at PVI Ch. {format_ch(ch)}: length {length:g} m is below the minimum "
                          f"{need:g} m for {v:g} km/h", observed=f"L = {length:g} m", required=f">= {need:g} m",
                          evidence=[(fl["id"], "curve_report")], **kw)
        else:
            yield passed(evidence=[fl["id"]], **kw)


def _coef(text, pat):
    return [float(x) for x in re.findall(pat, text or "")]


def c35_transition_length(ctx):
    hilly, _ = _terrain(ctx)
    r110, r111, r117 = (ctx.clause(i)["value"] for i in ("R110", "R111", "R117"))
    comfort = _coef(r110, r"Ls\s*=\s*([\d.]+)\s*V\^3")
    cform = re.search(r"C\s*=\s*([\d.]+)\s*/\s*\(\s*([\d.]+)\s*\+\s*V\s*\)\s*,\s*([\d.]+)\s*-\s*([\d.]+)", r110)
    runoff73 = _coef(r111, r"([\d.]+)\s*V\^2\s*/\s*R")
    runoff38 = _coef(r117, r"([\d.]+)\s*V\^2\s*/\s*R")
    if not (comfort and cform and len(runoff73) >= 2 and runoff38):
        raise NotVerifiable("transition formulae not readable from register rows R110/R111/R117")
    a, b, cmin, cmax = map(float, cform.groups())
    k73 = runoff73[1] if hilly else runoff73[0]
    ruling = _ruling(ctx, hilly)[0]
    for c in _need_curves(ctx):
        if c["role"] == "ALIGNMENT_KMZ" or _row_unread(c):   # unread row: C09 reports it once
            continue
        kw = {"key": f"transition:{c['key']}", "chainage_m": c["ch"]}
        (ls, fl), (r, fr) = _val(ctx, c, "transition_m"), _val(ctx, c, "radius_m")
        if ls is None and r is not None and "transition_m" not in c["why"]:
            yield _blank(ctx, c, "transition", fl, _val(ctx, c, "design_speed_kmph")[0] or ruling, r, kw["key"])
            continue
        if ls is None or r is None:
            yield not_verifiable(fl if ls is None else fr, **kw)
            continue
        v = _val(ctx, c, "design_speed_kmph")[0] or ruling
        cc = min(cmax, max(cmin, a / (b + v)))
        irc73 = max(comfort[0] * v ** 3 / (cc * r), k73 * v * v / r)
        irc38 = runoff38[0] * v * v / r
        ev, both = [(fl["id"], SIDE[c["role"]]), (fr["id"], SIDE[c["role"]])], f"IRC:73 {irc73:.0f} m, IRC:38 {irc38:.0f} m"
        if ls < min(irc73, irc38) - 0.5:
            yield finding(f"Transition at Ch. {format_ch(c['ch'])} ({NAMES[c['role']]}): {ls:g} m is shorter than both "
                          f"formula values ({both}) for {v:g} km/h and R = {r:g} m", observed=f"Ls = {ls:g} m",
                          required=both, evidence=ev, **kw)
        elif ls < max(irc73, irc38) - 0.5:
            yield passed(f"transition {ls:g} m lies between the two editions' values ({both}); for officer judgement",
                         evidence=ev, **kw)
        else:
            yield passed(evidence=ev, **kw)
