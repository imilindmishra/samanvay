"""GAD rules (T-52): Schedule B vs General Arrangement Drawings. API: samanvay/rules/engine.py.

C04-GAD  attributes of matched structures (span arrangement, overall length, deck width, vertical clearance, skew)
C03-GAD  presence: Schedule B structures without a GAD, GADs without a Schedule B structure (NOT_VERIFIABLE instead
         of 'no GAD' while the GAD reader left outlined pages unread for its OCR page budget: gad_coverage facts)
C30-GAD  GAD vertical clearance vs the IRC:SP:84 minimum where Schedule B does not already decide it (C14 does)

Matching reuses the structure rules (type family + chainage within match_tol_m, greedy by distance).
Drawing reader (two-token rule): a GAD value with a `not_verifiable` companion is never compared; the
reason is quoted in a NOT_VERIFIABLE outcome. A GAD whose type/chainage is unverified is never "extra".
"""
from collections import defaultdict

from samanvay.chainage import format_ch
from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, passed
from samanvay.rules.structure import UNDERPASS, _design_ch, _fams, _n, _sch_b, _usable, _v, match, records, spans


def _gad(ctx):
    recs = records(ctx, "GAD")
    if not recs:
        raise NotVerifiable("missing input: structure (GAD)")
    why = defaultdict(dict)
    for f in ctx.facts("structure", "not_verifiable", "GAD"):
        attr, _, reason = str(f["value"]).partition(":")
        why[f["key_struct"]].setdefault(attr, reason or "not verified")
    for r in recs:
        r["why"] = why.get(r["key"], {})
    return recs


def _matched(ctx):
    sb = [r for r in _sch_b(ctx) if _design_ch(r)]
    return match(sb, _gad(ctx), ctx.param("match_tol_m"))[0]


def c04_gad_attributes(ctx):
    p = ctx.params
    for a, g in _matched(ctx):
        if not _usable(g):          # title type/chainage single-token: the match itself is uncertain
            ctx.examined += 1
            continue
        ch, where = a["ch"], f"{a['type']} at Ch. {format_ch(a['ch'])}"

        def cmp(attr, fa, fg, va, vg, ok, what):
            ev, key = [(a["f"][fa]["id"], "schedule_b"), (g["f"][fg]["id"], "gad")], f"{attr}:{a['key']}"
            if ok:
                return passed(key=key, chainage_m=ch, evidence=ev)
            return finding(f"{what} of the {where} differs: Schedule B {va}, GAD {vg}", observed=f"GAD: {vg}",
                           required=f"Schedule B: {va}", key=key, chainage_m=ch, evidence=ev)

        def unverified(attr, *gattrs):
            bad = [(x, g["why"][x]) for x in gattrs if x in g["why"]]
            if bad:
                return not_verifiable(f"GAD {bad[0][0]} of the {where} not verifiable: {bad[0][1]}",
                                      key=f"{attr}:{a['key']}", chainage_m=ch, evidence=[g["id"]])

        # span arrangement ('3x30' vs '3x32'); a GAD may print only the largest span (span_m without n_spans)
        sa, span_differs = spans(_v(a, "span_arrangement")), False
        if sa:
            nv = unverified("span_arrangement", "span_arrangement", "n_spans", "span_m")
            sg = spans(_v(g, "span_arrangement"))
            if nv:
                yield nv
            elif sg:
                ok = len(sa) == len(sg) and all(abs(x - y) <= p["span_tol_m"] for x, y in zip(sa, sg))
                span_differs = not ok
                yield cmp("span_arrangement", "span_arrangement", "span_arrangement", _v(a, "span_arrangement"),
                          _v(g, "span_arrangement"), ok, "Span arrangement")
            elif _n(g, "span_m") is not None:
                ok = abs(max(sa) - _n(g, "span_m")) <= p["span_tol_m"]
                span_differs = not ok
                yield cmp("span_arrangement", "span_arrangement", "span_m", f"largest span {max(sa):g} m",
                          f"span {_n(g, 'span_m'):g} m", ok, "Span")
        # scalar attributes: (outcome attribute, fact attribute, tolerance, label)
        for attr, fact, tol, label in (("structure_length", "overall_length_m", p["length_tol_m"], "Overall length"),
                                       ("structure_width", "width_m", p["width_tol_m"], "Deck width"),
                                       ("vertical_clearance", "vertical_clearance_m", p["clearance_tol_m"],
                                        "Vertical clearance"),
                                       ("skew", "skew_deg", p["skew_tol_deg"], "Skew")):
            va = _n(a, fact)
            if va is None or (attr == "structure_length" and span_differs):   # length follows from the spans
                continue
            nv = unverified(attr, fact)
            vg = _n(g, fact)
            if nv:
                yield nv
            elif vg is not None:
                unit = "deg" if fact == "skew_deg" else "m"
                yield cmp(attr, fact, fact, f"{va:g} {unit}", f"{vg:g} {unit}", abs(va - vg) <= tol, label)


def c03_gad_presence(ctx):
    tol = ctx.param("match_tol_m")
    sb = [r for r in _sch_b(ctx) if r["ch"] is not None]
    gad = _gad(ctx)
    no_ch = [g for g in gad if g["ch"] is None]
    if no_ch:
        yield not_verifiable(f"{len(no_ch)} GAD sheet(s) without a chainage in the title (typical drawings); "
                             f"not matched", key="structure_missing:GAD.no_chainage", evidence=[g["id"] for g in no_ch])
    gad = [g for g in gad if g["ch"] is not None]
    if not gad:
        return
    pairs, sb_only, gad_only = match(sb, gad, tol)
    skipped = ctx.facts("gad_coverage", "ocr_skipped")   # outlined GAD pages left unread, with the reason
    unread, why = len(skipped), ", ".join(sorted({str(f["value"]) for f in skipped}))
    fams = set().union(*map(_fams, gad))
    for fam in sorted({str(r["family"]) for r in sb_only if not _fams(r) & fams}):
        yield not_verifiable(f"the GAD volume has no {fam} drawings; not compared", key=f"structure_missing:{fam}@GAD")
    for r in sb_only:
        if not _fams(r) & fams:
            continue
        key, ch = f"structure_missing:{r['key']}", format_ch(r["ch"])
        if not _design_ch(r) or _v(r, "disposition") == "retain":
            yield not_verifiable(f"{r['type']} at {ch} is retained or given at an existing chainage; no GAD expected "
                                 f"or not matchable", key=key, chainage_m=r["ch"], evidence=[r["id"]])
            continue
        if unread:
            yield not_verifiable(f"{r['type']} at {ch} is in Schedule B; no GAD read within {tol} m, but {unread} "
                                 f"outlined GAD pages were not OCR'd ({why}); the GAD may be among them",
                                 key=key, chainage_m=r["ch"], evidence=[r["id"]])
            continue
        near = min(gad, key=lambda g: abs(g["ch"] - r["ch"]))
        yield finding(f"{r['type']} at Ch. {ch} is in Schedule B but has no GAD (none within {tol} m; nearest GAD "
                      f"sheet is the {near['type']} at Ch. {format_ch(near['ch'])})",
                      observed=f"Schedule B: {r['type']} at {ch}; GAD: none", required="a GAD for every Schedule B "
                      "structure of this type", key=key, chainage_m=r["ch"],
                      evidence=[(r["id"], "schedule_b"), (near["id"], "gad")])
    for g in gad_only:
        if not _usable(g):
            ctx.examined += 1
            continue
        ch = format_ch(g["ch"])
        yield finding(f"GAD of a {g['type']} at Ch. {ch} has no matching Schedule B structure (none within {tol} m)",
                      observed=f"GAD: {g['type']} at {ch}; Schedule B: none", required="every GAD structure listed in "
                      "Schedule B", key=f"structure_missing:{g['key']}", chainage_m=g["ch"], evidence=[(g["id"], "gad")])
    for a, g in pairs:
        yield passed(key=f"structure_missing:{a['key']}", chainage_m=a["ch"],
                     evidence=[(a["id"], "schedule_b"), (g["id"], "gad")])


def c30_gad_clearance(ctx):
    tol = ctx.param("clearance_tol_m")
    for a, g in _matched(ctx):
        kind = UNDERPASS.get(g["type"]) or ("overpass" if g["type"] == "VOP" else None)
        vg = _n(g, "vertical_clearance_m")
        if not kind or vg is None:
            continue
        key, ch = f"vertical_clearance:{a['key']}:gad", a["ch"]
        if "vertical_clearance_m" in g["why"] or not _usable(g):
            yield not_verifiable(f"GAD vertical clearance of the {g['type']} at {format_ch(ch)} not verifiable: "
                                 f"{g['why'].get('vertical_clearance_m', 'title type/chainage unverified')}",
                                 key=key, chainage_m=ch, evidence=[g["id"]])
            continue
        va = _n(a, "vertical_clearance_m")
        if va is not None and abs(va - vg) <= tol:   # same value as Schedule B: C14 reports it
            ctx.examined += 1
            continue
        need = ctx.param(f"{kind}_vertical_m")
        ev = [(g["f"]["vertical_clearance_m"]["id"], "gad")]
        if vg < need:
            yield finding(f"GAD of the {g['type']} at Ch. {format_ch(ch)} shows vertical clearance {vg:g} m, below the "
                          f"minimum {need:g} m", observed=f"GAD: {vg:g} m", required=f">= {need:g} m", key=key,
                          chainage_m=ch, evidence=ev)
        else:
            yield passed(key=key, chainage_m=ch, evidence=ev)
