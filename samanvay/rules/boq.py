"""BOQ / estimate rules (T-23): C06 arithmetic, overrides, cached errors, roll-ups; C24-BOQ duplicates and units;
C24-NEAR near-duplicate items."""
import re
from collections import Counter, defaultdict

from samanvay.extract.estimate import refs
from samanvay.rules.engine import NotVerifiable, finding, num, passed

PER_UNIT = (10, 100, 1000)  # "rate per 10/100/1000 units": amount = qty x rate / n
_A1 = re.compile(r"([A-Z]{1,3})(\d+)")


def _col_row(a1):
    m = _A1.fullmatch(a1)
    return (m.group(1), int(m.group(2))) if m else (None, None)


def _cols(a, b):
    n = lambda s: sum((ord(ch) - 64) * 26 ** i for i, ch in enumerate(reversed(s)))
    return n(a), n(b)


def _covers(rng, col, row):
    """Does an 'A1' or 'A1:B9' reference cover column col (letters), row?"""
    a, _, b = rng.partition(":")
    (ca, ra), (cb, rb) = _col_row(a), _col_row(b or a)
    if ca is None or cb is None:
        return False
    lo, hi = sorted(_cols(ca, cb))
    return lo <= _cols(col, col)[0] <= hi and min(ra, rb) <= row <= max(ra, rb)


def _fmt(v):
    return f"Rs {v:,.0f}"


class Estimate:
    def __init__(self, ctx):
        self.rows = defaultdict(dict)  # 'Sheet!R5' -> {attribute: fact}
        for f in ctx.facts("boq_item", role="COST_ESTIMATE"):
            self.rows[f["key_struct"]][f["attribute"]] = f
        self.totals = defaultdict(dict)
        for f in ctx.facts("boq_total", role="COST_ESTIMATE"):
            self.totals[f["key_struct"]][f["attribute"]] = f
        self.abstract = defaultdict(dict)
        for f in ctx.facts("abstract_line", role="COST_ESTIMATE"):
            self.abstract[f["key_struct"]][f["attribute"]] = f
        self.xl = defaultdict(list)
        for f in ctx.facts("xl_cell", role="COST_ESTIMATE"):
            self.xl[f["attribute"]].append(f)
        self.params = {a: ctx.facts("param", a, "COST_ESTIMATE") for a in ("tpc_cr", "civil_cost_cr")}
        tpcs = [num(f) for f in self.params["tpc_cr"] if num(f)]
        self.tpc_inr = max(tpcs) * 1e7 if tpcs else None
        if not (self.rows or self.totals or self.abstract or self.xl):
            raise NotVerifiable("missing input: boq_item / boq_total / abstract_line / xl_cell (COST_ESTIMATE)")

    def cell_value(self, sheet, a1):
        for group in (self.totals, self.rows, self.abstract):
            for attrs in group.values():
                for f in attrs.values():
                    if f["sheet"] == sheet and f["cell"] == a1 and f["attribute"] == "amount":
                        return f
        return None


def _same_printed(typed, src):
    """typed equals src to the typed value's printed decimals (at least 2): 82.72 vs 82.7200001, not 1 vs 1.3."""
    t = f"{typed:.10g}"
    d = max(len(t.partition(".")[2]) if "e" not in t else 10, 2)
    return abs(typed - src) <= 0.5 * 10 ** -d + 1e-12


def _override_source(est, key, typed):
    """(source fact, equal?) for an override whose sibling links imply a source cell, else (None, None)."""
    src = next((x for x in est.xl["override_source"] if x["key_struct"] == key), None)
    if src is None or typed is None or num(src) is None:
        return None, None
    return src, _same_printed(typed, num(src))


def _severity(est, impact, ctx):
    if est.tpc_inr and abs(impact) / est.tpc_inr * 100 > ctx.param("tpc_critical_pct"):
        return "Critical"
    return None


def _impact_txt(est, impact):
    return f" ({abs(impact) / est.tpc_inr * 100:.2f}% of TPC)" if est.tpc_inr else ""


def c06_estimate_arithmetic(ctx):
    est = Estimate(ctx)
    tol = ctx.param("money_tol_inr")
    done = set()  # amount cells already reported
    lines = 0
    # 1. cached formula errors: one finding per sheet; evidence = cells where the error starts (not the cells that
    #    only inherit it from another error cell)
    errs = est.xl["cached_error"]
    at = defaultdict(list)
    for f in errs:
        done.add(f["key_struct"])
        at[f["sheet"]].append(_col_row(f["cell"]))
    by_sheet = defaultdict(list)
    for f in errs:
        by_sheet[f["sheet"]].append(f)
    for sheet, fs in sorted(by_sheet.items()):
        roots = [f for f in fs if not any(_covers(a1, col, row) for sh, a1 in refs(f["text"], sheet)
                                          for col, row in at.get(sh, []))] or fs
        kinds = ", ".join(f"{k} x{n}" for k, n in sorted(Counter(f["value"] for f in fs).items()))
        eg = "; ".join(f"{f['cell']} {f['text']}" for f in roots[:3])
        yield finding(f"{len(fs)} formula cell(s) on {sheet} return errors ({kinds}); "
                      f"{len(roots)} where the error starts, e.g. {eg}",
                      observed=f"{len(fs)} error cells ({kinds})",
                      required="formulas with valid references and numeric results",
                      key=f"arithmetic:{sheet}!errors", evidence=[f["id"] for f in roots])
    # 2. qty x rate = amount per line; hard-coded amounts
    for key, r in sorted(est.rows.items()):
        a_f = r.get("amount")
        if a_f is None:
            continue
        cell = f"{a_f['sheet']}!{a_f['cell']}"
        q, rate, a = (num(r[k]) if k in r else None for k in ("qty", "rate", "amount"))
        override = "override" in r
        diff = None
        if q is not None and rate is not None and a is not None:
            lines += 1
            exp = q * rate
            diff = a - exp
            if abs(diff) <= tol or ("amount_formula" in r and exp and
                                    any(abs(a * n - exp) <= tol * n for n in PER_UNIT)):
                diff = None
        if not (override or diff is not None):
            continue
        done.add(cell)
        ev = [r[k]["id"] for k in ("amount", "qty", "rate") if k in r]
        src, same = _override_source(est, cell, a) if override else (None, None)
        if same and diff is None:
            yield passed(f"Amount at {cell} is typed but equals its source {src['text']} ({num(src):g}); link it",
                         key=f"arithmetic:{cell}", evidence=[a_f["id"], src["id"]])
            continue
        if override:
            sib = [x for x in est.xl["override_sibling"] if x["key_struct"] == cell]
            ev += [x["id"] for x in sib] + ([src["id"]] if src else [])
            sib_txt = f"; sibling {sib[0]['value']} holds {sib[0]['text']}" if sib else ""
            src_txt = f"; the source its neighbours imply, {src['text']}, holds {num(src):g}" if src else ""
            msg = f"Amount at {cell} is a typed constant where the neighbouring amounts are formulas{sib_txt}{src_txt}"
        else:
            msg = f"Amount at {cell} is not quantity x rate"
        if diff is not None:
            swap = sorted(str(int(round(a)))) == sorted(str(int(round(a - diff))))
            msg += f"; differs by {_fmt(diff)}{_impact_txt(est, diff)}" + (" (digits transposed?)" if swap else "")
            sev, req = _severity(est, diff, ctx), f"{_fmt(a - diff)} (= {q:g} x {rate:g})"
        else:
            sev, req = "Minor", "a formula (= quantity x rate) like the neighbouring cells"
            if src:
                req = f"{num(src):g} ({src['text']}), linked like the neighbouring cells"
        yield finding(msg, observed=_fmt(a), required=req, key=f"arithmetic:{cell}", severity=sev, evidence=ev)
    # 3. other hard-coded constants among formulas (not on a BOQ line)
    for f in est.xl["override"]:
        if f["key_struct"] in done:
            continue
        done.add(f["key_struct"])
        sib = [x for x in est.xl["override_sibling"] if x["key_struct"] == f["key_struct"]]
        src, same = _override_source(est, f["key_struct"], num(f))
        if same:
            yield passed(f"Cell {f['key_struct']} is typed but equals its source {src['text']} ({num(src):g}); link it",
                         key=f"arithmetic:{f['key_struct']}", evidence=[f["id"], src["id"]])
            continue
        yield finding(f"Cell {f['key_struct']} is a typed constant where the neighbouring cells are formulas"
                      + (f"; the source they imply, {src['text']}, holds {num(src):g}" if src else ""),
                      observed=str(f["value"]),
                      required=(f"{num(src):g} ({src['text']}), linked like the neighbouring cells" if src else
                                "a formula like the neighbouring cells")
                      + (f" ({sib[0]['value']}: {sib[0]['text']})" if sib else ""),
                      key=f"arithmetic:{f['key_struct']}", severity="Minor",
                      evidence=[f["id"]] + [x["id"] for x in sib] + ([src["id"]] if src else []))
    # 4. SUM sub-totals cover every line above them
    by_sheet = defaultdict(list)
    for r in est.rows.values():
        if "amount" in r:
            by_sheet[r["amount"]["sheet"]].append(r["amount"])
    tot_rows = defaultdict(list)
    for t in est.totals.values():
        if "amount" in t:
            tot_rows[t["amount"]["sheet"]].append(_col_row(t["amount"]["cell"])[1])
    for key, t in sorted(est.totals.items()):
        f = t.get("amount")
        if f is None or not re.match(r"(?i)^=\s*SUM\(", f["text"] or ""):
            continue
        col, row = _col_row(f["cell"])
        prev = max([x for x in tot_rows[f["sheet"]] if x < row], default=0)
        rng = [a1 for sh, a1 in refs(f["text"], f["sheet"]) if sh == f["sheet"]]
        block = [a for a in by_sheet[f["sheet"]] if _col_row(a["cell"])[0] == col and prev < _col_row(a["cell"])[1] < row]
        missing = [a for a in block if not any(_covers(x, col, _col_row(a["cell"])[1]) for x in rng)]
        lines += 1
        if not missing:
            continue
        omitted = sum(num(a) or 0 for a in missing)
        cells = ", ".join(a["cell"] for a in missing)
        yield finding(f"Sub-total {f['sheet']}!{f['cell']} ({f['text']}) leaves out {cells}; "
                      f"{_fmt(omitted)} missing{_impact_txt(est, omitted)}",
                      observed=_fmt(num(f) or 0), required=f"{_fmt((num(f) or 0) + omitted)} (sum of all lines)",
                      key=f"arithmetic:{f['sheet']}!{f['cell']}", severity=_severity(est, omitted, ctx),
                      evidence=[f["id"]] + [a["id"] for a in missing])
    # 5. abstract lines = the sheet totals they quote; recap lines add up to civil cost and TPC
    for key, ab in sorted(est.abstract.items()):
        a_f, src = ab.get("amount"), ab.get("source_ref")
        if a_f is None or src is None:
            continue
        sh, _, a1 = str(src["value"]).rpartition("!")
        t = est.cell_value(sh, a1)
        if t is None:
            continue
        lines += 1
        d = (num(a_f) or 0) - (num(t) or 0)
        if abs(d) > tol:
            yield finding(f"Abstract line {a_f['sheet']}!{a_f['cell']} differs from the total it quotes ({src['value']})",
                          observed=_fmt(num(a_f) or 0), required=f"{_fmt(num(t) or 0)} ({src['value']})",
                          key=f"arithmetic:{a_f['sheet']}!{a_f['cell']}", severity=_severity(est, d, ctx),
                          evidence=[a_f["id"], t["id"]])
    yield from _recap_rollup(ctx, est, tol)
    ctx.examined += lines
    yield passed(f"{lines} lines and totals re-computed", key="arithmetic:estimate")


def _recap_rollup(ctx, est, tol):
    """Per recap sheet: lines above the civil-cost row add to it; civil + lines up to the TPC row add to TPC."""
    civ = {f["sheet"]: f for f in est.params["civil_cost_cr"] if f["sheet"]}
    for tpc in est.params["tpc_cr"]:
        sheet, c_f = tpc["sheet"], civ.get(tpc["sheet"])
        if c_f is None:
            continue
        c_row, t_row = _col_row(c_f["cell"])[1], _col_row(tpc["cell"])[1]
        abs_ = [ab for ab in est.abstract.values() if "amount" in ab and ab["amount"]["sheet"] == sheet]
        amt = [ab["amount"] for ab in abs_]
        above = [a for a in amt if _col_row(a["cell"])[1] < c_row]
        between = [ab for ab in abs_ if c_row < _col_row(ab["amount"]["cell"])[1] < t_row]
        # lines that quote other cells of the recap (intermediate sub-totals, SUMs of lines) cannot be re-added
        # safely: check TPC only when every line in between is a constant, a link to another sheet or a % of civil
        if any(sh == sheet and a1 != c_f["cell"] for ab in between if "formula" in ab
               for sh, a1 in refs(ab["formula"]["value"], sheet)):
            between = []
        between = [ab["amount"] for ab in between]
        civil, total = num(c_f) * 1e7, num(tpc) * 1e7
        for name, got, parts, base, fact in (("Total civil cost", civil, above, 0.0, c_f),
                                             ("Total Project Cost", total, between, civil, tpc)):
            if not parts:
                continue
            want = base + sum(num(a) or 0 for a in parts)
            d = got - want
            if abs(d) > tol + 1e-9 * abs(got):
                yield finding(f"{name} on {sheet} does not equal the sum of the recap lines above it "
                              f"(difference {_fmt(d)}{_impact_txt(est, d)})", observed=_fmt(got),
                              required=f"{_fmt(want)} (sum of {len(parts)} lines" + (" + civil cost)" if base else ")"),
                              key=f"arithmetic:{sheet}!{fact['cell']}", severity=_severity(est, d, ctx),
                              evidence=[fact["id"]] + [a["id"] for a in parts])


# ---------- C24-BOQ ----------
_UNITS = {"cum": "cum", "cu.m": "cum", "cu m": "cum", "m3": "cum", "cubic metre": "cum", "sqm": "sqm", "sq.m": "sqm",
          "sq m": "sqm", "m2": "sqm", "square metre": "sqm", "rm": "m", "rmt": "m", "metre": "m", "mtr": "m", "m": "m",
          "sqmt": "sqm", "sq.mt": "sqm", "sq mt": "sqm", "cumt": "cum", "cu.mt": "cum", "cu mt": "cum",
          "no": "no", "nos": "no", "number": "no", "numbers": "no", "each": "no", "t": "t", "mt": "t", "tonne": "t",
          "ton": "t", "kg": "kg", "ha": "ha", "hectare": "ha", "km": "km", "ls": "ls", "l.s": "ls", "lump sum": "ls"}


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(s or "").lower())).strip()


def _unit(s):
    u = re.sub(r"\s+", " ", str(s or "").strip().lower().rstrip("."))
    return _UNITS.get(u, u)


def _boq_rows(ctx):
    """({key_struct: {attribute: fact}} of described BOQ lines, set of (sheet, row) of structure-sheet rows)."""
    rows = defaultdict(dict)
    for f in ctx.facts("boq_item", role="COST_ESTIMATE"):
        rows[f["key_struct"]][f["attribute"]] = f
    rows = {k: r for k, r in rows.items() if "description" in r and _norm(r["description"]["value"])
            and not str(r["description"]["value"]).lstrip().startswith("#")}  # error text, not a description
    if not rows:
        raise NotVerifiable("missing input: boq_item.description (COST_ESTIMATE)")
    # rows of structure sheets are one structure each (own chainage): identical designs are not duplicates
    structs = {(f["sheet"], _col_row(f["cell"] or "")[1]) for f in ctx.facts("structure", role="COST_ESTIMATE")}
    return rows, structs


def _sig(r):
    return tuple(num(r[a]) if a in r else None for a in ("qty", "rate", "amount"))


def _exact_dup(r1, r2):
    """The pair C24-BOQ reports: same sheet, same normalised description, same quantity, rate and amount."""
    d1, d2 = r1["description"], r2["description"]
    return d1["sheet"] == d2["sheet"] and _norm(d1["value"]) == _norm(d2["value"]) and _sig(r1) == _sig(r2) \
        and None not in _sig(r1)


def c24_boq_duplicates(ctx):
    rows, structs = _boq_rows(ctx)
    ctx.examined += len(rows)
    same = defaultdict(list)
    for k, r in sorted(rows.items(), key=lambda kv: kv[1]["description"]["id"]):
        if (r["description"]["sheet"], _col_row(r["description"]["cell"] or "")[1]) in structs:
            continue
        same[(r["description"]["sheet"], _norm(r["description"]["value"]), _sig(r))].append(r)
    for (sheet, _, sig), grp in same.items():
        if len(grp) < 2 or None in sig:
            continue
        d = grp[0]["description"]
        cells = ", ".join(r["description"]["cell"] for r in grp)
        for r in grp[1:]:
            yield finding(f"BOQ item '{d['value']}' appears {len(grp)} times on {sheet} ({cells}) "
                          f"with the same quantity, rate and amount", observed=f"{sheet}!{r['description']['cell']}",
                          required=f"listed once ({sheet}!{d['cell']})", key=f"boq_duplicate:{r['description']['key_struct']}",
                          evidence=[x["id"] for x in (d, r["description"]) + tuple(r[a] for a in ("qty", "amount") if a in r)])
    units = defaultdict(lambda: defaultdict(list))
    for r in rows.values():
        if "unit" in r and re.search(r"[a-z]", _unit(r["unit"]["value"])):
            units[_norm(r["description"]["value"])][_unit(r["unit"]["value"])].append(r["unit"])
    for desc, by_u in sorted(units.items()):
        if len(by_u) < 2:
            continue
        txt = "; ".join(f"{u} at {', '.join(f['sheet'] + '!' + f['cell'] for f in fs)}" for u, fs in sorted(by_u.items()))
        yield finding(f"BOQ item '{desc}' is measured in different units", observed=txt,
                      required="one unit of measurement for the same item", key=f"boq_duplicate:unit@{desc[:60]}",
                      evidence=[f["id"] for fs in by_u.values() for f in fs])
    yield passed(f"{len(rows)} BOQ lines checked for duplicates and units", key="boq_duplicate:estimate")


# ---------- C06-SUM / C06-LINK / C06-LABEL: formula patterns (facts from samanvay.extract.formulas) ----------
def _xl_formula(ctx, prefix, counter):
    """(examined count, {(doc_id, key_struct): {attribute: fact}}) of the xl_formula facts whose attribute starts with
    prefix (per document: two workbooks may share sheet names)."""
    cnt = ctx.facts("xl_formula", counter, "COST_ESTIMATE")
    if not cnt:
        raise NotVerifiable(f"missing input: xl_formula.{counter} (COST_ESTIMATE workbook formulas not read)")
    n = sum(int(num(f) or 0) for f in cnt)
    ctx.examined += n
    got = defaultdict(dict)
    for f in ctx.facts("xl_formula", role="COST_ESTIMATE"):
        if f["attribute"].startswith(prefix):
            got[(f["doc_id"], f["key_struct"])][f["attribute"]] = f
    return n, got


def c06_sum_ranges(ctx):
    n, got = _xl_formula(ctx, "sum_short", "sums_checked")
    # bill-sheet sub-totals are already checked line by line by C06
    c06 = {(f["doc_id"], f["sheet"], f["cell"]) for f in ctx.facts("boq_total", "amount", "COST_ESTIMATE")
           if re.match(r"(?i)^=\s*SUM\(", f["text"] or "")}
    for (_doc, key), fs in sorted(got.items()):
        f, o = fs.get("sum_short"), fs.get("sum_short_omitted")
        if f is None or o is None or (f["doc_id"], f["sheet"], f["cell"]) in c06:
            continue
        cached, omitted = num(f), num(o) or 0
        dyn = "sum_short_dynamic" in fs  # INDIRECT/OFFSET/INDEX could reach the cells: uses not all visible
        yield finding(f"{key} ({f['text']}) stops short of {o['text']} just next to its range; those cells hold "
                      f"{omitted:g} more in the same column and "
                      + ("no direct reference to them was found" if dyn else
                         "no other formula in the workbook refers to them"),
                      observed=f"{f['text']} = {cached:g}" if cached is not None else f"{f['text']} = {f['value']}",
                      required=(f"{cached + omitted:g} " if cached is not None else "") + f"(range extended over {o['text']})",
                      key=f"arithmetic:{key}", severity="Minor" if dyn else None,
                      evidence=[f["id"], o["id"]])
    yield passed(f"{n} single-range SUMs checked against the rows next to them", key="arithmetic:sum_ranges")


def c06_link_outliers(ctx):
    n, got = _xl_formula(ctx, "link_outlier", "links_checked")
    for (_doc, key), fs in sorted(got.items()):
        f, s = fs.get("link_outlier"), fs.get("link_outlier_sibling")
        if f is None or s is None:
            continue
        yield finding(f"{key} ({f['text']}) links sheet '{f['value']}' where the other links in its column and row "
                      f"point to sheet '{s['value']}' (e.g. {s['cell']} {s['text']})",
                      observed=f"{f['text']}", required=f"a link to '{s['value']}' like {s['cell']}, or a note why not",
                      key=f"arithmetic:{key}", evidence=[f["id"], s["id"]])
    yield passed(f"{n} cross-sheet links checked against their column and row", key="arithmetic:links")


def c06_label_formula(ctx):
    from samanvay.extract.formulas import BASE
    n, got = _xl_formula(ctx, "label_mismatch", "labels_checked")
    for (_doc, key), fs in sorted(got.items()):
        f, d = fs.get("label_mismatch"), fs.get("label_mismatch_detail")
        if f is None or d is None:
            continue
        lab, _, frm = str(d["value"]).partition("; formula: ")
        yield finding(f"{key}: the label '{f['value']}' does not match the formula {f['text']} "
                      f"({lab.removeprefix('label: ')}; the formula uses {frm})",
                      observed=f"{f['text']} ({frm})", required=f"{lab.removeprefix('label: ')} as the label states",
                      key=f"arithmetic:{key}", severity="Minor" if BASE.search(f["value"] or "") else None,
                      evidence=[f["id"], d["id"]])
    yield passed(f"{n} labelled totals / percentage bases checked against their formulas", key="arithmetic:labels")


# ---------- C24-NEAR: near-duplicate BOQ items (token similarity, rapidfuzz) ----------
_TOK = re.compile(r"[a-z]+|\d+(?:\.\d+)?")
_ROMAN = re.compile(r"[ivx]{1,5}")
# compared exactly, never fuzzily: units, sides / carriageways, scope qualifiers, number words
_HARD = set(_UNITS) | {"mm", "cm", "metres", "meter", "meters", "mtr", "sqmt", "cumt", "kg", "tonnes", "ltr", "litre",
                       "litres", "liters", "dia", "kva", "kw", "mpa", "left", "right", "lhs", "rhs", "both", "side",
                       "sides", "inbound", "outbound", "upstream", "downstream", "up", "down", "uphill", "downhill",
                       "increasing", "decreasing", "inner", "outer", "north", "south", "east", "west", "upto",
                       "beyond", "above", "below", "exceeding", "over", "under", "with", "without", "including",
                       "excluding", "new", "existing", "main", "service", "slip", "median", "one", "two", "three",
                       "four", "five", "six", "single", "double", "twin", "triple"}
_STOP = {"a", "an", "the", "of", "and", "in", "on", "for", "to", "at", "by", "as", "per", "or", "etc", "all", "from",
         "into", "its", "their", "such", "that", "this", "which", "is", "be", "shall"}
_SUB = re.compile(r"^\s*(\(?[a-z]\)|\(?[ivx]{1,5}\)|[a-z]\.|[ivx]{1,5}\.)\s", re.I)       # "(i) ..", "a) ..", "b. .."
_CONT = re.compile(r"^\s*(-?\s*do\s*-|ditto|as\s+above|same\s+as|but\b|and\b|&|extra\s+for|add\s+for|deduct)", re.I)
_SUBCODE = re.compile(r"^\(.*\)$|^[a-z]\)?\.?$|^[ivx]{1,5}\)?\.?$")                       # (i), (A), a), ii
_MIN_WORDS = 4  # shorter descriptions are sub-item lines ("One Side", "120 cm Circular"): never compared


def _split(desc):
    """(hard tokens: numbers, single letters, roman numerals, units, sides, qualifiers; soft words in order)."""
    hard, soft = [], []
    for t in _TOK.findall(str(desc).lower()):
        if t[0].isdigit():
            hard.append(f"{float(t):g}")
        elif t in _STOP:
            continue
        elif len(t) == 1 or _ROMAN.fullmatch(t) or t in _HARD:
            hard.append(t)
        else:
            soft.append(t)
    return sorted(hard), soft


def _residual(a, b):
    """Words of a not matched in b, in a's order (multiset difference)."""
    left = Counter(b)
    out = []
    for w in a:
        if left[w]:
            left[w] -= 1
        else:
            out.append(w)
    return out


_NEGATION = ("un", "non", "non-")


def _near(x, y, thr):
    """Hard tokens and unit equal; soft words similar by token_sort_ratio and every differing word a spelling variant
    of the other side's differing words (joined in order: 'sub base' ~ 'subbase'); an extra phrase on one side only
    (a continuation / sub-item of the other) never matches."""
    from rapidfuzz import fuzz
    if x["hard"] != y["hard"] or (x["unit"] and y["unit"] and x["unit"] != y["unit"]):
        return False
    if fuzz.token_sort_ratio(" ".join(x["soft"]), " ".join(y["soft"])) < thr:
        return False
    wa, wb = _residual(x["soft"], y["soft"]), _residual(y["soft"], x["soft"])
    if any(a == p + b or b == p + a for a in wa for b in wb for p in _NEGATION):  # stabilised / unstabilised
        return False
    ra, rb = "".join(wa), "".join(wb)
    return (not ra and not rb) or bool(ra and rb and fuzz.ratio(ra, rb) >= thr)


def c24_boq_near_duplicates(ctx):
    """Near-identical item descriptions on one sheet (Minor) or on copies of one bill sheet (Advisory) that C24-BOQ
    does not report as exact duplicates; one finding per group."""
    thr = ctx.param("near_dup_ratio")
    rows, structs = _boq_rows(ctx)
    items = []
    for k, r in sorted(rows.items(), key=lambda kv: kv[1]["description"]["id"]):
        d = r["description"]
        code = str(r["item_code"]["value"]).strip() if "item_code" in r else ""
        hard, soft = _split(d["text"] or d["value"])  # text: the whole description when the value is cut
        if (d["sheet"], _col_row(d["cell"] or "")[1]) in structs or _SUB.match(d["value"]) or _CONT.match(d["value"]) \
                or _SUBCODE.match(code) or len(soft) < _MIN_WORDS \
                or not any(num(r[a]) for a in ("qty", "amount") if a in r):  # not billable: nothing double counted
            continue
        items.append({"key": k, "r": r, "hard": hard, "soft": soft,
                      "unit": _unit(r["unit"]["value"]) if "unit" in r else None,
                      "bill": (d["doc_id"], re.sub(r"[\W_]+", "", d["sheet"].lower()))})
    ctx.examined += len(items)
    by_bill = defaultdict(list)
    for it in items:
        by_bill[it["bill"]].append(it)
    # ponytail: all pairs within one bill (n^2; ~35 lines per sheet in practice), a token index if bills reach thousands
    for cross in (False, True):  # one sheet (Minor), then copies of one bill sheet (Advisory): grouped separately
        parent, linked = {}, set()

        def root(k):
            while parent.get(k, k) != k:
                k = parent[k]
            return k
        for grp in by_bill.values():
            for i, x in enumerate(grp):
                for y in grp[i + 1:]:
                    if (x["r"]["description"]["sheet"] != y["r"]["description"]["sheet"]) == cross \
                            and not _exact_dup(x["r"], y["r"]) and _near(x, y, thr):
                        parent[root(y["key"])] = root(x["key"])
                        linked |= {x["key"], y["key"]}
        groups = defaultdict(list)
        for it in items:
            if it["key"] in linked:
                groups[root(it["key"])].append(it)
        for grp in groups.values():
            ds = [g["r"]["description"] for g in grp]
            sheets = sorted({d["sheet"] for d in ds})
            cells = ", ".join(f"{d['sheet']}!{d['cell']}" for d in ds)
            # the very same description with different quantities is often one item repeated under several sub-heads
            # (e.g. excavation under culverts and under bridges): Advisory, worded as a question
            same = len({(tuple(g["hard"]), tuple(g["soft"])) for g in grp}) == 1
            what = "the same description" if same else "near-identical descriptions"
            ask = ("; check they are separate sub-heads and not the same work counted twice" if same else "")
            yield finding(f"Possible duplicate BOQ item: {len(grp)} lines with {what} "
                          f"('{str(ds[0]['value'])[:80]}') on {' and '.join(sheets)} ({cells}){ask}",
                          observed=cells, required="each item listed once, or the descriptions made to show the difference",
                          key=f"boq_duplicate:{'bill@' if cross else ''}{grp[1]['key']}",
                          severity="Advisory" if cross or same else None, evidence=[d["id"] for d in ds])
    yield passed(f"{len(items)} BOQ lines compared for near-duplicate descriptions", key="boq_duplicate:near")
