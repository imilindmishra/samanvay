"""C03-RPT: structure counts stated in the main report / PATSC deck (every table row and sentence) vs Schedule B.

One outcome per document location (role + page/slide) and type, at most one finding per type family (VUP/LVUP/SVUP
are one family) and location. A location stating two or more different counts for one type (e.g. single-cell and
double-cell box culverts, two span groups) is not compared at all. Schedule B count = structures listed of that type; when the list also has untyped culverts/bridges, its
summary table's count of the type, else the type is not compared (a box or pipe count is never compared with the
whole culvert group); a location's explicit group count ("culverts 50") is compared with the whole group. A
major-bridge count is also accepted with the viaducts stated at the same place added (viaducts are major bridges in
Schedule B). Counts are not compared between report pages (no self-consistency finding).
"""
from collections import defaultdict

from samanvay.rules.chainage import _GROUPS
from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, passed

NAMES = {"MJB": "major bridges", "MNB": "minor bridges", "BOX": "box culverts", "PIPE": "pipe culverts",
         "SLAB": "slab culverts", "CULVERT": "culverts (all kinds)", "BRIDGE": "bridges (all kinds)",
         "VUP": "vehicular underpasses", "LVUP": "light vehicular underpasses", "SVUP": "small vehicular underpasses",
         "PUP": "pedestrian/cattle underpasses", "VOP": "vehicular overpasses", "ROB": "road over bridges",
         "RUB": "road under bridges", "FLYOVER": "flyovers", "IC": "interchanges", "FOB": "foot over bridges",
         "SYPHON": "canal syphons", "VIADUCT": "viaducts"}
GEN = {s: g for g, ss in _GROUPS.items() for s in ss}     # BOX -> CULVERT
FAMILY = {"LVUP": "VUP", "SVUP": "VUP"}                    # one finding per family and location


def c03_report_counts(ctx):
    rep = ctx.facts("report_structure_count", "stated_count")
    if not rep:
        raise NotVerifiable("missing input: structure counts in the main report / PATSC deck")
    listed = defaultdict(list)
    for f in ctx.facts("structure", "type", "SCHEDULE_B"):
        listed[str(f["value"] or "").strip().upper()].append(f["id"])
    summary = {}
    for f in ctx.facts("structure_count", "stated_count", "SCHEDULE_B"):
        summary.setdefault(f["key_struct"], f)
    if not listed and not summary:
        raise NotVerifiable("missing input: structure (SCHEDULE_B)")

    def schb(k):
        """(count, evidence ids, wording) for type k, or None (no separate Schedule B count)."""
        if k in _GROUPS:
            ids = [i for b in sorted(_GROUPS[k] | {k}) for i in listed.get(b, [])]
            return (len(ids), ids[:1], "lists") if ids else None
        if listed.get(k) and not listed.get(GEN.get(k)):
            return len(listed[k]), listed[k][:1], "lists"
        if k in summary:
            return int(ctx.num(summary[k]) or 0), [summary[k]["id"]], "summary states"
        return None

    at = defaultdict(lambda: defaultdict(list))             # (role, page) -> {type: [facts]}; one per value
    for f in sorted(rep, key=lambda f: f["id"]):
        at[(f["source_role"], f["page"])][f["key_struct"]].append(f)
    for (role, page), st in sorted(at.items(), key=lambda x: (x[0][0] or "", x[0][1] or 0)):
        via = int(ctx.num(st["VIADUCT"][0]) or 0) if st.get("VIADUCT") else 0
        if any(len({int(ctx.num(f) or 0) for f in fs}) > 1 for k, fs in st.items() if k != "VIADUCT"):
            # the page states two counts of one type (single/double cell, two spans, LHS/RHS): unreliable
            yield not_verifiable(f"{role} page {page} states several counts of one structure type",
                                 key=f"structure_missing:{role}.count.p{page}",
                                 evidence=[f["id"] for fs in st.values() for f in fs])
            continue
        flagged = set()                                     # type families already flagged at this location
        for k, fs in sorted(st.items()):
            if k == "VIADUCT":                              # only widens what a major-bridge count may mean
                continue
            f, n = fs[0], int(ctx.num(fs[0]) or 0)
            key = f"structure_missing:{role}.count.{k}.p{page}"
            sb = schb(k)
            if sb is None:
                why = ("Schedule B lists untyped " + NAMES[GEN[k]].split()[0] + "; a sub-type count is not compared"
                       if listed.get(GEN.get(k)) else "Schedule B gives no count of that kind")
                yield not_verifiable(f"{role} page {page} states {n} {NAMES.get(k, k)}; {why}", key=key,
                                     evidence=[f["id"]])
                continue
            want, ids, how = sb
            ev = [(f["id"], "A")] + [(i, "B") for i in ids]
            if want in ({n, n + via} if k == "MJB" else {n}):
                yield passed(key=key, evidence=ev)
            elif FAMILY.get(k, k) not in flagged:
                flagged.add(FAMILY.get(k, k))
                yield finding(f"{role} page {page} states {n} {NAMES.get(k, k)}; Schedule B {how} {want}",
                              observed=f"{role} p{page}: {n}", required=f"Schedule B: {want}", key=key, evidence=ev)
