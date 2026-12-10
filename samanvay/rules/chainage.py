"""Chainage-family rules (T-20): C01 project limits, C02 TCS coverage, C05 schedule sums, C23 hygiene.
API: samanvay/rules/engine.py. Reference limits: Schedule B project start/end, else Schedule A.
Facts of one table row share an extract, so rows are grouped by extract id (document order = page, y).
"""
import json, re
from collections import Counter, defaultdict

from samanvay.chainage import format_ch
from samanvay.rules.engine import NotVerifiable, finding, not_verifiable, num, passed

TCS_ROLES = ("TCS_SCHEDULE", "SCHEDULE_B")
POINT_ENTITIES = ("structure", "junction", "facility")   # design-chainage point items checked against the limits
DESIGN_ROLES = ("SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D", "TCS_SCHEDULE")


def _order(fs):
    f = min(fs.values(), key=lambda f: f["id"])
    try:
        y = json.loads(f["bbox"])[1] if f["bbox"] else 0
    except (ValueError, TypeError, IndexError):
        y = 0
    return (f["page"] or 0, y, f["id"])


def rows(ctx, entity, role):
    """Table rows of one entity/role as {attribute: fact}, in document order."""
    g = defaultdict(dict)
    for f in ctx.facts(entity, None, role):
        g[f["extract_id"]].setdefault(f["attribute"], f)
    return sorted(g.values(), key=_order)


def n(fs, attr):
    return num(fs[attr]) if attr in fs and fs[attr]["value"] is not None else None


def limits(ctx):
    """(start, end, [fact ids], role) of the project, or None."""
    for role in ("SCHEDULE_B", "SCHEDULE_A"):
        s, e = ctx.facts("project", "start_m", role), ctx.facts("project", "end_m", role)
        if s and e and num(s[0]) is not None and num(e[0]) is not None:
            return int(num(s[0])), int(num(e[0])), [s[0]["id"], e[0]["id"]], role
    return None


def _round_tol_m(f, unit_m):
    """Half a unit of the last printed decimal of the value, in metres (km figures: '56.23' -> 5 m)."""
    s = str(f["value"])
    dec = min(len(s.split(".")[1]) if "." in s else 0, 3)
    return 0.5 * 10 ** -dec * unit_m if unit_m > 1 else 0


# ---------------- C01 ----------------
def c01_project_limits(ctx):
    lim = limits(ctx)
    if not lim:
        raise NotVerifiable("missing input: project start/end chainage (Schedule B or Schedule A)")
    start, end, ids, ref_role = lim
    ref = {"start_m": (start, ids[0]), "end_m": (end, ids[1])}
    tol = ctx.param("chainage_tol_m")
    for role in ("SCHEDULE_A", "SCHEDULE_B"):
        if role == ref_role:
            continue
        for attr, (want, rid) in ref.items():
            for f in ctx.facts("project", attr, role)[:1]:
                got, key, ev = num(f), f"project_limits:{role}.{attr[:-2]}", [(rid, "A"), (f["id"], "B")]
                if got is not None and abs(got - want) > tol:
                    yield finding(f"Project {attr[:-2]} differs: {ref_role} Ch. {format_ch(want)}, {role} Ch. "
                                  f"{format_ch(got)}", observed=f"{role}: Ch. {format_ch(got)}",
                                  required=f"{ref_role}: Ch. {format_ch(want)}", key=key, chainage_m=int(got),
                                  evidence=ev)
                elif got is not None:
                    yield passed(key=key, chainage_m=want, evidence=ev)
    length = end - start
    # the existing highway's length (Schedule A existing-chainage stretches) is a different, legitimate measure
    ends = {a: [num(f) for f in ctx.facts("existing_stretch", a, "SCHEDULE_A") if num(f) is not None]
            for a in ("from_m", "to_m")}
    existing = max(ends["to_m"]) - min(ends["from_m"]) if ends["from_m"] and ends["to_m"] else None
    by_role = defaultdict(list)
    for f in ctx.facts("project", "length_m"):
        by_role[f["source_role"]].append((f, num(f), 1))
    for f in ctx.facts("param", "project_length_km"):
        if num(f) is not None:
            by_role[f["source_role"]].append((f, num(f) * 1000, 1000))
    for role, vals in sorted(by_role.items()):
        vals = [(f, v, abs(v - length), max(ctx.param("length_tol_m"), _round_tol_m(f, u))) for f, v, u in vals
                if v is not None]
        if not vals:
            continue
        key = f"project_limits:{role}.length"
        # every mention must give the design or the existing length; each other value is its own finding
        bad = [x for x in vals if not (x[2] <= x[3] or existing is not None and abs(x[1] - existing) <= x[3])]
        if not bad:
            yield passed(key=key, evidence=[(ids[0], "A"), (vals[0][0]["id"], "B")])
            continue
        for v in sorted({round(x[1], 3) for x in bad}):
            hits = [x[0] for x in bad if round(x[1], 3) == v]
            where = ", ".join(sorted({f"p.{f['page']}" if f["page"] is not None else (f["sheet"] or "-") for f in hits}))
            yield finding(f"{role} states the project length as {v / 1000:.3f} km ({where}); the limits Ch. "
                          f"{format_ch(start)} - {format_ch(end)} ({ref_role}) give {length / 1000:.3f} km",
                          observed=f"{v / 1000:.3f} km", required=f"{length / 1000:.3f} km", key=key,
                          evidence=[(ids[0], "A"), (ids[1], "A")] + [(f["id"], "B") for f in hits])


# ---------------- C02 ----------------
def _tcs_rows(ctx, role):
    out = []
    for fs in rows(ctx, "tcs_row", role):
        a, b = n(fs, "from_m"), n(fs, "to_m")
        if a is not None and b is not None and b > a:      # reversed rows: C23
            out.append((a, b, n(fs, "length_m"), fs))
    return sorted(out, key=lambda r: (r[0], r[1]))


def _sides(rs):
    """Split by side when the schedule gives LHS/RHS rows (both-side rows go to each)."""
    side = lambda fs: str(fs["side"]["value"]).upper() if "side" in fs else ""
    named = sorted({side(r[3]) for r in rs} & {"LHS", "RHS"})
    if not named:
        return [("", rs)]
    return [(s, [r for r in rs if side(r[3]) in (s, "") or side(r[3]) not in ("LHS", "RHS")]) for s in named]


def c02_tcs_coverage(ctx):
    ctol, ltol = ctx.param("chainage_tol_m"), ctx.param("length_tol_m")
    lim = limits(ctx)
    found = False
    for role in TCS_ROLES:
        rs = _tcs_rows(ctx, role)
        if not rs:
            continue
        found = True
        for a, b, stated, fs in rs:
            key = f"tcs_coverage:{role}.row@{int(a)}"
            if stated is not None and abs(stated - (b - a)) > ltol:
                yield finding(f"{role} TCS row Ch. {format_ch(a)} - {format_ch(b)}: stated length {stated:g} m, "
                              f"To - From = {b - a:g} m", observed=f"{stated:g} m", required=f"{b - a:g} m",
                              key=key, chainage_m=int(a), evidence=[fs["length_m"]["id"], fs["from_m"]["id"]])
            else:
                yield passed(key=key, chainage_m=int(a), evidence=[fs["from_m"]["id"]])
        for side, srs in _sides(rs):
            tag = f"{role}{'.' + side if side else ''}"
            end, end_fs = srs[0][1], srs[0][3]
            for a, b, _, fs in srs[1:]:
                if a - end > ctol:
                    yield finding(f"{tag} TCS rows leave a gap of {a - end:g} m from Ch. {format_ch(end)} to "
                                  f"{format_ch(a)}", observed=f"gap {format_ch(end)} - {format_ch(a)}",
                                  required="consecutive rows meet (next From = previous To)",
                                  key=f"tcs_coverage:{tag}.gap@{int(end)}", chainage_m=int(end),
                                  evidence=[(end_fs["to_m"]["id"], "A"), (fs["from_m"]["id"], "B")])
                elif end - a > ctol:
                    yield finding(f"{tag} TCS rows overlap by {end - a:g} m at Ch. {format_ch(a)} - "
                                  f"{format_ch(end)}", observed=f"overlap {format_ch(a)} - {format_ch(end)}",
                                  required="consecutive rows meet (next From = previous To)",
                                  key=f"tcs_coverage:{tag}.overlap@{int(a)}", chainage_m=int(a),
                                  evidence=[(end_fs["to_m"]["id"], "A"), (fs["from_m"]["id"], "B")])
                if b > end:
                    end, end_fs = b, fs
            if not lim:
                yield not_verifiable("project limits not stated; TCS extent and total not checked",
                                     key=f"tcs_coverage:{tag}.total")
                continue
            start, stop, ids, ref_role = lim
            for what, got, want, fs, attr in (("starts", srs[0][0], start, srs[0][3], "from_m"),
                                              ("ends", end, stop, end_fs, "to_m")):
                key = f"tcs_coverage:{tag}.{what}"
                ev = [(fs[attr]["id"], "A"), (ids[0 if what == "starts" else 1], "B")]
                if abs(got - want) > ctol:
                    yield finding(f"{tag} TCS rows {what} at Ch. {format_ch(got)}; the project {what[:-1]}s at Ch. "
                                  f"{format_ch(want)} ({ref_role})", observed=f"Ch. {format_ch(got)}",
                                  required=f"Ch. {format_ch(want)}", key=key, chainage_m=int(got), evidence=ev)
                else:
                    yield passed(key=key, chainage_m=int(want), evidence=ev)
            total = sum(s if s is not None else b - a for a, b, s, _ in srs)
            key = f"tcs_coverage:{tag}.total"
            if abs(total - (stop - start)) > ltol:
                yield finding(f"{tag} TCS row lengths add up to {total:g} m; the project length is "
                              f"{stop - start} m", observed=f"{total:g} m", required=f"{stop - start} m", key=key,
                              evidence=[(ids[0], "B"), (ids[1], "B")] + [(r[3]["from_m"]["id"], "A") for r in srs[:1]])
            else:
                yield passed(key=key, evidence=[ids[0], ids[1]])
    if not found:
        raise NotVerifiable("missing input: tcs_row.from_m/to_m (TCS schedule or Schedule B)")


# ---------------- C05 ----------------
_BUCKETS = [("syphon", "SYPHON"), ("box", "BOX"), ("pipe", "PIPE"), ("slab", "SLAB"), ("culvert", "CULVERT"),
            ("major", "MJB"), ("minor", "MNB"), ("railway", "ROB"), ("rob", "ROB"), ("grade", "GS"),
            ("underpass", "UP"), ("bridge", "BRIDGE")]
_GROUPS = {"CULVERT": {"BOX", "PIPE", "SLAB"}, "BRIDGE": {"MJB", "MNB"}}   # generic kind -> specific kinds


def _bucket(text):
    t = str(text or "").lower()
    return next((b for k, b in _BUCKETS if k in t), None)


def _count_outcomes(tag, stated, listed):
    """stated {bucket: fact}, listed {bucket: [ids]} -> outcomes; generic list items compare per group."""
    out, done = [], set()
    plan = []
    for gen, specs in _GROUPS.items():
        if listed.get(gen) and (specs | {gen}) & set(stated):
            plan.append((gen.lower() + "s (all kinds)", specs | {gen}))
            done |= specs | {gen}
    plan += [(b, {b}) for b in sorted(set(stated) - done)]
    for name, bs in plan:
        facts = [stated[b] for b in sorted(bs) if b in stated]
        want = sum(int(num(f) or 0) for f in facts)
        ids = [i for b in sorted(bs) for i in listed.get(b, [])]
        key = f"schedule_total:{tag}.count.{name.split()[0]}"
        if not ids:
            if want:
                out.append(not_verifiable(f"{tag} summary states {want} {name}; no list of them was read",
                                          key=key, evidence=[f["id"] for f in facts]))
            continue
        ev = [(f["id"], "A") for f in facts] + [(i, "B") for i in ids[:1]]
        if want != len(ids):
            out.append(finding(f"{tag} summary table states {want} {name}; its lists hold {len(ids)}",
                               observed=f"stated {want}", required=f"{len(ids)} listed", key=key, evidence=ev))
        else:
            out.append(passed(key=key, evidence=ev))
    return out


TOTALS = {"stated_total_m": "Total", "stated_total_lhs_m": "LHS total", "stated_total_rhs_m": "RHS total",
          "stated_total_count": "count total"}


def _half(fs, attr):
    """Half a unit of the last printed digit of a stated figure (the extractor's round_m for the length column)."""
    if attr in ("length_m", "stated_total_m") and n(fs, "round_m") is not None:
        return n(fs, "round_m")
    s = str(fs[attr]["value"])
    return 0.5 * 10 ** -min(len(s.split(".")[1]) if "." in s else 0, 3)


def _agrees(stated, target, half, tol, ks=(1, 2)):
    """stated == k x target (k = 2: a both-sides figure) within tol or the printed rounding; a figure printed in km
    where the rows are in m (or scaled the other way) agrees in its own unit."""
    return any(abs(stated * u - k * target) <= k * max(tol, half * u) for k in ks for u in (1, 1000, 0.001))


def _own(fs):
    """A row's figure for its table's length / total column: Length, else LHS + RHS, else To - From."""
    if n(fs, "length_m") is not None:
        return n(fs, "length_m")
    if n(fs, "length_lhs_m") is not None or n(fs, "length_rhs_m") is not None:
        return (n(fs, "length_lhs_m") or 0) + (n(fs, "length_rhs_m") or 0)
    a, b = n(fs, "from_m"), n(fs, "to_m")
    return abs(b - a) if a is not None and b is not None else 0


def _is_total(fs):
    return any(a in fs for a in TOTALS)


def _total_outcomes(rs, tol, where, keybase, empty=None):
    """Each stated total of a range table vs the sum of its OWN column over the rows it closes: a Sub Total the rows
    since the previous total, a (grand) Total the rows since the previous grand total. Rows of another table
    (table_id) start afresh. empty(key, fs) -> outcome for a total with no rows above it."""
    since_sub, since_all, i, tid = [], [], 0, object()
    for fs in rs:
        t = fs["table_id"]["value"] if "table_id" in fs else None
        if t is not None and t != tid:
            since_sub, since_all, tid = [], [], t
        if not _is_total(fs):
            if "from_m" in fs or "length_m" in fs or "length_lhs_m" in fs or "length_rhs_m" in fs:
                since_sub.append(fs); since_all.append(fs)
            continue
        i += 1
        level = str(fs["total_level"]["value"]) if "total_level" in fs else "grand"
        rows_ = since_sub if level == "sub" else since_all
        for attr, name in TOTALS.items():
            if attr not in fs:
                continue
            key = f"{keybase}#{i}" + ("" if attr == "stated_total_m" else "." + attr.split("_")[2])
            tot, stated = fs[attr], num(fs[attr])
            if stated is None or not rows_:
                if empty:
                    yield empty(key, tot)
                continue
            if attr == "stated_total_m":
                sums = [sum(_own(x) for x in rows_)]
                if any("side" in x and x["side"]["value"] == "BHS" for x in rows_):   # 'Both sides' counted twice
                    sums.append(sum(_own(x) * (2 if "side" in x and x["side"]["value"] == "BHS" else 1) for x in rows_))
            else:
                col = {"stated_total_lhs_m": "length_lhs_m", "stated_total_rhs_m": "length_rhs_m"}.get(attr, "count")
                sums = [sum(n(x, col) or 0 for x in rows_)]
            # integer-printed rows add up exactly: a flat tolerance; rows printed coarser (km) add their rounding
            extra = sum(h for x in rows_ for h in [_half(x, "length_m") if "length_m" in x else 0] if h > 0.5)
            if attr == "stated_total_count":
                ok, sev = stated == sums[0], "Advisory" if abs(stated - sums[0]) <= 1 else None
            else:
                ok, sev = any(_agrees(stated, s_, _half(fs, attr), tol + extra, (1, 2) if attr == "stated_total_m"
                                      else (1,)) for s_ in sums), None
            if ok:
                yield passed(key=key, evidence=[tot["id"]])
                continue
            band = tol * len(rows_) + extra           # up to tol per row, plus the summed printed rounding
            if sev is None and attr != "stated_total_count" and any(_agrees(stated, s_, _half(fs, attr), band)
                                                                    for s_ in sums):
                sev = "Advisory"         # within a rounding per row: likely a rounding artefact
            unit = "" if attr == "stated_total_count" else " m"
            # evidence: the Total and the last row it closes (a table-level outcome: no single chainage)
            yield finding(f"{where}: stated {name} {stated:g}{unit}, the rows add up to {sums[0]:g}{unit} "
                          f"({len(rows_)} rows)", observed=f"{stated:g}{unit}", required=f"{sums[0]:g}{unit}", key=key,
                          severity=sev, evidence=[(tot["id"], "A"), (next(iter(rows_[-1].values()))["id"], "B")])
        since_sub = []
        if level != "sub":
            since_all = []


def c05_schedule_sums(ctx):
    tol = ctx.param("length_tol_m")
    # (1) a table's stated Total rows vs its own column over the rows they close (range_row tables: C42)
    kinds = {f["entity"] for a in TOTALS for f in ctx.facts(None, a)} - {"range_row"}
    for kind in sorted(kinds):
        for role in sorted({f["source_role"] for a in TOTALS for f in ctx.facts(kind, a)}):
            yield from _total_outcomes(
                rows(ctx, kind, role), tol, f"{role} {kind.replace('_', ' ')} table", f"schedule_total:{role}.{kind}",
                empty=lambda key, tot: not_verifiable(f"{kind} total row without readable rows", key=key,
                                                      evidence=[tot["id"]]))
    # (2) stated type / grand totals vs the sum of their rows (TCS schedule summary)
    for ent in ("tcs_type", "tcs_summary"):
        rows_len = {(f["source_role"], f["key_struct"]): f for f in ctx.facts(ent, "rows_length_m")}
        for t in ctx.facts(ent, "total_length_m"):
            r = rows_len.get((t["source_role"], t["key_struct"]))
            key = f"schedule_total:{t['source_role']}.{ent}.{t['key_struct'] or 'all'}"
            if r is None or num(r) is None or num(t) is None:
                yield not_verifiable(f"{ent} stated total without rows", key=key, evidence=[t["id"]])
            elif abs(num(t) - num(r)) > tol:
                yield finding(f"{t['source_role']} summary: {t['key_struct'] or 'grand total'} stated "
                              f"{num(t):g} m, its rows add up to {num(r):g} m", observed=f"{num(t):g} m",
                              required=f"{num(r):g} m", key=key, evidence=[(t["id"], "A"), (r["id"], "B")])
            else:
                yield passed(key=key, evidence=[t["id"], r["id"]])
    # (3) summary-table counts vs listed items (Sch B structure_count, Sch A existing_summary)
    stated = {_bucket(f["key_struct"]) or f["key_struct"]: f for f in ctx.facts("structure_count", "stated_count")}
    if stated:
        listed = defaultdict(list)
        for f in ctx.facts("structure", "type", "SCHEDULE_B"):
            listed[_bucket(f["value"]) or f["value"]].append(f["id"])
        yield from _count_outcomes("SCHEDULE_B", stated, listed)
    stated = {}
    for f in ctx.facts("existing_summary", None, "SCHEDULE_A"):
        b = _bucket(f["attribute"])
        if b and b not in stated:
            stated[b] = f
    if stated:
        listed = defaultdict(list)
        for fs in rows(ctx, "existing_structure", "SCHEDULE_A"):
            cat = str(fs["category"]["value"]) if "category" in fs else ""
            typ = str(fs["type"]["value"]) if "type" in fs else ""
            row = str(next(iter(fs.values()))["text"] or "").lower()   # the row's remarks ('Canal Syphon')
            b = "SYPHON" if "syphon" in row else _bucket(typ) if cat == "culvert" else None
            b = b or _bucket(cat.replace("_", " "))
            if b:
                listed[b].append(next(iter(fs.values()))["id"])
        yield from _count_outcomes("SCHEDULE_A", stated, listed)


# ---------------- C23 ----------------
def c23_chainage_hygiene(ctx):
    tol = ctx.param("chainage_tol_m")
    lim = limits(ctx)
    if not lim:
        yield not_verifiable("project limits not stated; chainages not checked against them",
                             key="chainage_format:limits")
    kinds = sorted({(f["source_role"] or "", f["entity"]) for f in ctx.facts(None, "from_m") if f["entity"] != "range_row"})
    for role, ent in kinds:
        for fs in rows(ctx, ent, role):
            a, b = n(fs, "from_m"), n(fs, "to_m")
            if a is None or b is None:
                continue
            key = f"chainage_format:{role}.{ent}@{int(a)}"
            ev = [(fs["from_m"]["id"], "A"), (fs["to_m"]["id"], "B")]
            sys_ = str(fs["ch_system"]["value"]) if "ch_system" in fs else "design"
            if b < a and sys_ != "other_road":   # a crossing highway's own chainage may run the other way
                yield finding(f"{role} {ent.replace('_', ' ')} row runs backwards: From Ch. {format_ch(a)} > To Ch. "
                              f"{format_ch(b)}", observed=f"From {format_ch(a)}, To {format_ch(b)}",
                              required="From < To", key=key, chainage_m=int(a), evidence=ev)
                continue
            if lim and role in DESIGN_ROLES + ("SCHEDULE_A",) and sys_ == "design":
                yield _outside(lim, tol, role, ent, a, b, fs["from_m"], key)
            else:
                yield passed(key=key, chainage_m=int(a), evidence=ev)
    if lim:
        for ent in POINT_ENTITIES:
            for role in DESIGN_ROLES:
                for fs in rows(ctx, ent, role):
                    if "from_m" in fs or str(fs.get("chainage_system", {"value": ""})["value"]) == "existing":
                        continue
                    f = fs.get("chainage_m") or next(iter(fs.values()))
                    ch = n(fs, "chainage_m") if "chainage_m" in fs else f["key_chainage_m"]
                    if ch is not None:
                        yield _outside(lim, tol, role, ent, ch, ch, f,
                                            f"chainage_format:{role}.{ent}@{int(ch)}")
    yield from _order_outcomes(ctx, tol)


def range_tables(ctx, roles=("SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D")):
    """{(role, table id, entity): [row facts in document order]} of range tables that carry a table id (generic
    range_row tables: key_struct; Schedule B kind tables: table_id); Total rows left out."""
    out = defaultdict(list)
    for ent in sorted({f["entity"] for f in ctx.facts(None, "from_m")}):
        for role in roles:
            for fs in rows(ctx, ent, role):
                tid = next(iter(fs.values()))["key_struct"] if ent == "range_row" else \
                    fs["table_id"]["value"] if "table_id" in fs else None
                if tid and not _is_total(fs) and n(fs, "from_m") is not None:
                    out[(role, tid, ent)].append(fs)
    return out


def _side_group(fs):
    return (str(fs["side"]["value"]) if "side" in fs else "", str(fs["group"]["value"]) if "group" in fs else "")


def _out_of_order(ch, tol):
    """Rows (indexes) outside the longest ascending run of From chainages; [] when sorted, None when more than
    max(1, 10 %) of the rows (not an ascending table) or fewer than 5 rows."""
    if len(ch) < 5:
        return None
    best, prev = [1] * len(ch), [-1] * len(ch)   # ponytail: O(n^2) longest ascending run; tables are a few 100 rows
    for i in range(len(ch)):
        for j in range(i):
            if ch[j] <= ch[i] + tol and best[j] + 1 > best[i]:
                best[i], prev[i] = best[j] + 1, j
    i, keep = max(range(len(ch)), key=lambda k: (best[k], -k)), set()
    while i >= 0:
        keep.add(i); i = prev[i]
    out = [k for k in range(len(ch)) if k not in keep]
    return out if len(out) <= max(1, round(0.1 * len(ch))) else None


def _row_type(fs):
    """The row's item type: its first plain-text cell, else a plain-text remark ('' when neither)."""
    g = str(fs["group"]["value"]) if "group" in fs else ""
    r = str(fs["remarks"]["value"]) if "remarks" in fs else ""
    return g or (r if re.search(r"[A-Za-z]{3}", r) and not re.search(r"\d", r) else "")


def _type_runs(rs):
    """Consecutive rows of one item type; a row without a type belongs to the run it continues (e.g. the rows of a
    group carried over from the previous page). [(type, [rows])]."""
    runs = []
    for fs in rs:
        t = _row_type(fs)
        if not runs or t and t != runs[-1][0]:
            runs.append((t, []))
        runs[-1][1].append(fs)
    return runs


def _order_outcomes(ctx, tol):
    """A row out of ascending From order within a run of rows of one item type (a new type starts a new sequence;
    when most rows sit in runs shorter than 5 the whole table is one sequence; a list per side is judged per side
    when the sequence as printed does not ascend): the rows outside the longest
    ascending run, when they are at most max(1, 10 %) of at least 5 rows (Advisory). A table with lists of at least 5 rows
    for two or more sides is always judged per side: a list grouped by side is not out of order where one side's list
    starts."""
    for (role, tid, ent), rs in sorted(range_tables(ctx).items()):
        seen, runs = defaultdict(int), _type_runs(rs)
        per_side = Counter(_side_group(fs)[0] for fs in rs)       # lists per side over the whole table
        if sum(len(r) for _, r in runs if len(r) < 5) > len(rs) / 2:
            runs = [("", rs)]            # types alternate (or name each row's place): judge the table as printed
        for typ, run in runs:
            seen[typ] += 1
            base = f"chainage_format:{role}.{tid}.order" + (f".{typ[:30]}" if typ else "") + \
                (f"#{seen[typ]}" if seen[typ] > 1 else "")
            seqs = {"": run}
            if sum(1 for s, k in per_side.items() if s and k >= 5) > 1 or \
                    _out_of_order([n(fs, "from_m") for fs in run], tol) is None:
                seqs = defaultdict(list)
                for fs in run:
                    seqs[_side_group(fs)[0]].append(fs)
            for side, seq in sorted(seqs.items()):
                key = base + (f".{side}" if side else "")
                if len(seq) < 5:
                    continue
                ch = [n(fs, "from_m") for fs in seq]
                out = _out_of_order(ch, tol)
                if not out:
                    yield passed(key=key, evidence=[seq[0]["from_m"]["id"]])
                    continue
                keep = set(range(len(ch))) - set(out)
                where = f"{role} {ent.replace('_', ' ')} table {tid}" + (f" ({side})" if side else "")
                for k in out:
                    nb = max((x for x in keep if x < k), default=None)
                    yield finding(f"{where}: row Ch. {format_ch(ch[k])} is out of chainage order (row {k + 1} of "
                                  f"{len(ch)}" + (f", after Ch. {format_ch(ch[nb])})" if nb is not None else ")"),
                                  observed=f"Ch. {format_ch(ch[k])} at row {k + 1}",
                                  required="rows in ascending chainage", key=f"{key}@{int(ch[k])}",
                                  chainage_m=int(ch[k]), severity="Advisory",
                                  evidence=[(seq[k]["from_m"]["id"], "A")] + ([(seq[nb]["from_m"]["id"], "B")]
                                                                              if nb is not None else []))


def _outside(lim, tol, role, ent, a, b, fact, key):
    start, end, ids, ref_role = lim
    if a < start - tol or b > end + tol:
        where = f"Ch. {format_ch(a)}" + (f" - {format_ch(b)}" if b != a else "")
        return finding(f"{role} {ent.replace('_', ' ')} at {where} lies outside the project limits Ch. "
                      f"{format_ch(start)} - {format_ch(end)} ({ref_role})", observed=where,
                      required=f"within Ch. {format_ch(start)} - {format_ch(end)}", key=key, chainage_m=int(a),
                      evidence=[(fact["id"], "A"), (ids[0], "B"), (ids[1], "B")])
    return passed(key=key, chainage_m=int(a), evidence=[fact["id"]])


# ---------------- C42 ----------------
JUNCTION_ROW = re.compile(r"(?i)junction|intersection|\bjn\.?\b")
OWN_LENGTH = re.compile(r"slip|connecting|ramp|link|approach|loop")   # entity names of roads with their own length
def c42_range_tables(ctx):
    """Arithmetic of every From/To/Length schedule table (extract/ranges.py; generic Schedule B tables read by
    extract/sch_b.py): each row's Length (and LHS / RHS length) = To - From, LHS + RHS = the row's Length, and each
    Total row = the sum of its own column over the rows above it. A length or total of exactly twice the span is a
    both-sides figure and agrees. Roads with their own length (slip / connecting roads, ramps, loops) and rows at a
    junction are exempt from Length = To - From only. Overlaps (C24-RANGE), row order and backward rows (C23) are
    not checked here, and totals of tables already read by a specific extractor are C05's."""
    tol = ctx.param("length_tol_m")
    # Sch C/D pages where C05 checks the total of a table another extractor read (it does so only with a Total row)
    totalled = {f["entity"] for a in TOTALS for f in ctx.facts(None, a)} - {"range_row"}
    covered = {(f["doc_id"], f["page"]) for f in ctx.facts(None, "from_m") if f["entity"] in totalled}
    tables = defaultdict(list)
    # every Schedule B/C/D row that states From, To and a length, whichever extractor read it
    ents = sorted({(f["entity"], f["source_role"]) for a in ("length_m", "length_lhs_m", "length_rhs_m") + tuple(TOTALS)
                   for f in ctx.facts(None, a) if f["source_role"] in ("SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D")})
    for ent, role in ents:
        if ent == "tcs_row":
            continue                                   # TCS rows: C02 checks them
        for fs in rows(ctx, ent, role):
            f0 = next(iter(fs.values()))
            if ent == "range_row" or ("from_m" in fs and "to_m" in fs):
                tables[(f0["doc_id"], role, f0["key_struct"] if ent == "range_row" else ent)].append(fs)
    if not tables:
        raise NotVerifiable("no From/To/Length table rows found in Schedules B-D")

    for (doc, role, struct), rs in tables.items():
        f0 = next(iter(rs[0].values()))
        ent = f0["entity"]
        where = f"{role} table on p.{f0['page']}" if ent == "range_row" else f"{role} {ent.replace('_', ' ')} table"
        for fs in rs:
            a, b = n(fs, "from_m"), n(fs, "to_m")
            if _is_total(fs) or a is None or b is None or b <= a:
                continue
            yield _row_outcome(fs, role, struct, where, tol,
                               own=bool(OWN_LENGTH.search(ent)) or bool(JUNCTION_ROW.search(fs["from_m"]["text"] or "")))
        if ent != "range_row" or role != "SCHEDULE_B" and (doc, f0["page"]) in covered:
            continue                                   # totals of other tables are C05's
        yield from _total_outcomes(rs, tol, where, f"schedule_total:{role}.{struct}")


def _row_outcome(fs, role, struct, where, tol, own):
    """One outcome per row: LHS / RHS (else Length) vs To - From (unless own), then LHS + RHS vs the row's Length.
    own: a road with its own length, or a row at a junction (it also counts the junction arms)."""
    a, b = n(fs, "from_m"), n(fs, "to_m")
    span, ln, lhs, rhs = b - a, n(fs, "length_m"), n(fs, "length_lhs_m"), n(fs, "length_rhs_m")
    # a row giving existing and design chainages: its length may follow either pair
    alt = [abs(n(fs, "alt_to_m") - n(fs, "alt_from_m"))] if n(fs, "alt_from_m") is not None and \
        n(fs, "alt_to_m") is not None else []
    key, ev = f"schedule_total:{role}.{struct}@{int(a)}", [(fs["from_m"]["id"], "A"), (fs["to_m"]["id"], "A")]
    bad, ids = [], []
    if not own:   # with side lengths given, the row Length is checked as LHS + RHS below
        if ln is not None and not (lhs or rhs) and not any(_agrees(ln, sp, _half(fs, "length_m"), tol)
                                                           for sp in [span] + alt):
            km = abs(ln * 1000 - span) < abs(ln - span)          # a length printed in km
            bad.append(f"Length {ln:g} {'km' if km else 'm'}"); ids.append(fs["length_m"]["id"])
        sides = [(name, v, attr) for name, v, attr in (("LHS", lhs, "length_lhs_m"), ("RHS", rhs, "length_rhs_m")) if v]
        ok = [any(_agrees(v, sp, _half(fs, attr), tol, (1,)) for sp in [span] + alt) for _, v, attr in sides]
        for (name, v, attr), good in zip(sides, ok):
            # a side shorter than the stretch is partial cover when the other side runs the whole stretch
            if not good and (v > span or not any(ok)):
                bad.append(f"{name} {v:g} m"); ids.append(fs[attr]["id"])
    if bad:
        return finding(f"{where}: row Ch. {format_ch(a)} - {format_ch(b)} states {', '.join(bad)}, but To - From "
                       f"is {span:g} m", observed=", ".join(bad), required=f"{span:g} m (To - From)", key=key,
                       chainage_m=int(a), evidence=ev + [(i, "B") for i in ids])
    if ln is not None and lhs is not None and rhs is not None and (lhs or rhs) and \
            abs(lhs + rhs - ln) > max(tol, _half(fs, "length_m")):
        return finding(f"{where}: row Ch. {format_ch(a)} - {format_ch(b)} states LHS {lhs:g} m + RHS {rhs:g} m = "
                       f"{lhs + rhs:g} m, but its Length is {ln:g} m", observed=f"{ln:g} m",
                       required=f"{lhs + rhs:g} m (LHS + RHS)", key=key + ".sides", chainage_m=int(a),
                       evidence=[(fs["length_m"]["id"], "A"), (fs["length_lhs_m"]["id"], "B"),
                                 (fs["length_rhs_m"]["id"], "B")])
    return passed(key=key, chainage_m=int(a), evidence=ev)


# ---------------- C24-RANGE ----------------
def c24_range_overlaps(ctx):
    """Schedule B range tables (walls, barriers, footpaths, service roads, drains ...): two rows of one table, on the
    same side (a both-sides row meets either side) and of the same kind (first text cell), whose stretches overlap or
    contain each other by more than min_overlap_m list the same stretch twice. Roads with their own length, TCS rows
    (C02) and rows on another road's chainage are not compared."""
    least = ctx.param("min_overlap_m")
    for (role, tid, ent), rs in sorted(range_tables(ctx, ("SCHEDULE_B",)).items()):
        if ent == "tcs_row" or OWN_LENGTH.search(ent):
            continue
        rs = [fs for fs in rs if n(fs, "to_m") is not None and n(fs, "to_m") > n(fs, "from_m")
              and str(fs["ch_system"]["value"] if "ch_system" in fs else "") != "other_road"]
        hits = 0
        groups = [_side_group(fs)[1] for fs in rs]
        per_row = len(rs) >= 5 and len({g for g in groups if g}) >= 0.8 * len(rs)   # type unique per row: ignore
        for i, x in enumerate(rs):
            for y in rs[i + 1:]:
                (sx, gx), (sy, gy) = _side_group(x), _side_group(y)
                if per_row:
                    gx = gy = ""
                if gx != gy or not (sx == sy or "BHS" in (sx, sy)):
                    continue
                a1, b1, a2, b2 = n(x, "from_m"), n(x, "to_m"), n(y, "from_m"), n(y, "to_m")
                ov = min(b1, b2) - max(a1, a2)
                if ov <= least:
                    continue
                hits += 1
                side = f" on {sx or sy}" if (sx or sy) else ""
                yield finding(f"SCHEDULE_B {ent.replace('_', ' ')} table {tid}: rows Ch. {format_ch(a1)} - "
                              f"{format_ch(b1)} and Ch. {format_ch(a2)} - {format_ch(b2)}{side} overlap by {ov:g} m",
                              observed=f"overlap {format_ch(max(a1, a2))} - {format_ch(min(b1, b2))}",
                              required="each stretch listed once (rows of one side do not overlap)",
                              key=f"duplicate:{role}.{tid}@{int(a1)}-{int(a2)}", chainage_m=int(max(a1, a2)),
                              evidence=[(x["from_m"]["id"], "A"), (y["from_m"]["id"], "B")])
        if not hits:
            yield passed(key=f"duplicate:{role}.{tid}", evidence=[rs[0]["from_m"]["id"]] if rs else [])


# ---------------- C15-RANGE ----------------
NOT_ROAD_WIDTH = re.compile(r"\brow\b|right\s+of\s+way|formation|\bland\b|corridor")
def c15_range_widths(ctx):
    """Width column of Schedule B range rows: a carriageway / lane / shoulder / service-road / footpath width (a
    plain 'Width' column of a service or slip road table) must lie in a plausible band (a length typed into the width
    cell is not a width; ROW / formation / land / corridor widths are skipped) and, for a service or slip road
    row naming a TCS type whose Schedule B description states that road's width, equal it."""
    lo, hi, tol = ctx.param("width_min_m"), ctx.param("width_max_m"), ctx.param("width_tol_m")
    legend = {(f["key_struct"], f["attribute"]): f for f in ctx.facts("tcs_type", None, "SCHEDULE_B")
              if f["attribute"] in ("service_road_width_m", "slip_road_width_m")}
    for ent in sorted({f["entity"] for f in ctx.facts(None, "width_m", "SCHEDULE_B") if f["entity"] != "structure"}):
        for fs in rows(ctx, ent, "SCHEDULE_B"):
            w, a = n(fs, "width_m"), n(fs, "from_m")
            if w is None or a is None:
                continue
            key, ev = f"cross_section_width:SCHEDULE_B.{ent}@{int(a)}", [(fs["width_m"]["id"], "A")]
            what = f"SCHEDULE_B {ent.replace('_', ' ')} row Ch. {format_ch(a)}"
            ref = legend.get((str(fs["tcs"]["value"]) if "tcs" in fs else None, f"{ent.split('_')[0]}_road_width_m"))
            lab = str(fs["width_label"]["value"]).lower() if "width_label" in fs else ""
            road = re.search(r"carriageway|\blane|shoulder|service|slip|foot\s*path|footway|paved|\bmcw\b", lab) or \
                (not lab.replace("width", "").strip(" ()m") and re.search(r"service|slip", ent))
            if NOT_ROAD_WIDTH.search(lab):
                continue                       # ROW / formation / land width: not a road width
            if road and not lo <= w <= hi:
                yield finding(f"{what}: width {w:g} m is not a plausible width (a length in the width column?)",
                              observed=f"{w:g} m", required=f"{lo:g} - {hi:g} m", key=key, chainage_m=int(a),
                              evidence=ev)
            elif ref is not None and num(ref) is not None and abs(w - num(ref)) > tol:
                yield finding(f"{what}: width {w:g} m, but its type {fs['tcs']['value']} states {num(ref):g} m",
                              observed=f"{w:g} m", required=f"{num(ref):g} m ({fs['tcs']['value']})", key=key,
                              chainage_m=int(a), evidence=ev + [(ref["id"], "B")])
            else:
                yield passed(key=key, chainage_m=int(a), evidence=ev)
