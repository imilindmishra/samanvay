"""Score a run against the blind answer key (research/eval_design.md §1, §4, §6).

score.py --key private/labels/answer_key.jsonl [--adj private/labels/adjudication.jsonl]
         --run runs/<id>/findings.jsonl --out runs/<id>/metrics.json [--tol-m 50]

findings.jsonl: one object per engine outcome (samanvay.rules.engine.export_jsonl):
  {finding_id, rule_id, family, attribute, struct, status, severity, chainage_m,
   locations: [{doc_role, page, chainage_m, struct}]}
Matching: same family AND attribute AND a location overlap (same doc role + page, same workbook sheet
with rows within 40, same structure id, or chainage within ±tol). One finding matches at most one key item; later matches of a taken item are
duplicates (FP). Precision uses adjudication verdicts when given (UNSURE excluded), else key matches.
Recall counts blind key items only (source missing or "blind").
"""
import argparse, json, math, sys
from pathlib import Path

Z95 = 1.959963984540054


def wilson(x, n, z=Z95):
    if not n:
        return None, None
    p = x / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, mid - half), min(1.0, mid + half)


def read_jsonl(path):
    if not path:
        return []
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def _locs(o):
    top = {k: o.get(k) for k in ("doc_role", "page", "chainage_m", "struct")}
    return list(o.get("locations") or []) + [top]


def _rows_near(a, b, rows=40):
    """Workbook cells count as the same place when their rows are within ~one printed page (or a row is unknown)."""
    import re
    ra, rb = (re.search(r"\d+", str(v or "")) for v in (a, b))
    return not ra or not rb or abs(int(ra.group()) - int(rb.group())) <= rows


def overlaps(a, b, tol_m):
    for x in _locs(a):
        for y in _locs(b):
            if x.get("doc_role") and x.get("page") is not None and \
                    (x["doc_role"], x["page"]) == (y.get("doc_role"), y.get("page")):
                return True
            if x.get("doc_role") and x.get("sheet") and (x["doc_role"], x["sheet"]) == (y.get("doc_role"), y.get("sheet")) \
                    and _rows_near(x.get("cell"), y.get("cell")):
                return True
            if x.get("struct") and x["struct"] == y.get("struct"):
                return True
            if x.get("chainage_m") is not None and y.get("chainage_m") is not None and \
                    abs(x["chainage_m"] - y["chainage_m"]) <= tol_m:
                return True
    return False


def matches(f, k, tol_m=50):
    return f.get("family") == k.get("family") and f.get("attribute") == k.get("attribute") and overlaps(f, k, tol_m)


def match(findings, key, tol_m=50):
    """finding_id -> key_id (one-to-one, greedy in finding_id order) and the set of duplicate finding ids."""
    taken, pairs, dups = set(), {}, set()
    for f in sorted(findings, key=lambda f: f["finding_id"]):
        hits = [k for k in key if matches(f, k, tol_m)]
        free = [k for k in hits if k["key_id"] not in taken]
        if free:
            pairs[f["finding_id"]] = free[0]["key_id"]; taken.add(free[0]["key_id"])
        elif hits:
            dups.add(f["finding_id"])
    return pairs, dups


def _rate(x, n):
    lo, hi = wilson(x, n)
    return {"x": x, "n": n, "value": x / n if n else None, "ci_low": lo, "ci_high": hi}


def _block(fam_findings, fam_all, fam_key, pairs, adj):
    blind = [k for k in fam_key if k.get("source", "blind") == "blind"]
    hit = set(pairs.values())
    recall = _rate(sum(k["key_id"] in hit for k in blind), len(blind))
    if adj is not None:
        verdicts = {f["finding_id"]: adj.get(f["finding_id"]) for f in fam_findings}
        tp = [i for i, v in verdicts.items() if v == "TP"]
        fp = [i for i, v in verdicts.items() if v == "FP"]
        unsure = sum(v == "UNSURE" for v in verdicts.values())
        unadjudicated = sum(v is None for v in verdicts.values())
    else:
        tp = [f["finding_id"] for f in fam_findings if f["finding_id"] in pairs]
        fp = [f["finding_id"] for f in fam_findings if f["finding_id"] not in pairs]
        unsure = unadjudicated = 0
    precision = _rate(len(tp), len(tp) + len(fp))
    p, r = precision["value"], recall["value"]
    sev = {f["finding_id"]: f.get("severity") for f in fam_findings}
    attempted = sum(o.get("status") in ("FINDING", "PASS", "NOT_VERIFIABLE") for o in fam_all)
    nv = sum(o.get("status") == "NOT_VERIFIABLE" for o in fam_all)
    return {"precision": precision, "recall": recall,
            "f1": 2 * p * r / (p + r) if p is not None and r is not None and p + r else None,
            "false_critical": sum(sev[i] == "Critical" for i in fp),
            "abstention": _rate(nv, attempted), "unsure": unsure, "unadjudicated": unadjudicated,
            "findings": len(fam_findings), "key_items": len(fam_key)}


def score(key, records, adjudication=None, tol_m=50):
    findings = [o for o in records if o.get("status", "FINDING") == "FINDING"]
    pairs, dups = match(findings, key, tol_m)
    adj = None if adjudication is None else {a["finding_id"]: a["verdict"] for a in adjudication}
    fams = sorted({k["family"] for k in key} | {o.get("family") for o in records if o.get("family")})
    out = {"families": {}, "tol_m": tol_m, "precision_source": "adjudication" if adj is not None else "key_match",
           "duplicates": len(dups)}
    for fam in fams:
        out["families"][fam] = _block([f for f in findings if f.get("family") == fam],
                                      [o for o in records if o.get("family") == fam],
                                      [k for k in key if k["family"] == fam], pairs, adj)
    out["overall"] = _block(findings, records, key, pairs, adj)
    return out


# ---------- S5: cell extraction (labeller-transcribed cells found in SAMANVAY's store) ----------
def _norm(v):
    """(number or None, text) of a printed value; chainages like 171+950 become metres."""
    import re
    t = " ".join(str(v if v is not None else "").replace(",", "").split()).lower()
    m = re.fullmatch(r"(\d{1,3})\s*\+\s*(\d{3}(?:\.\d+)?)", t)
    if m:
        return int(m.group(1)) * 1000 + float(m.group(2)), t
    try:
        return float(t.rstrip("%")), t
    except ValueError:
        return None, t


def _same(a, b):
    (na, ta), (nb, tb) = _norm(a), _norm(b)
    if na is not None and nb is not None:
        return abs(na - nb) <= 1e-6 * max(1.0, abs(na), abs(nb)) or abs(na - nb) < 0.005
    return ta == tb and ta != ""


NON_TABLE = "('pagetext', 'coverage', 'params', 'report_counts')"   # text-level facts, not table cells


def cell_accuracy(key, db_path, run_id=None):
    """Share of S5 key cells whose value SAMANVAY stored at the same place: PDF cells on the same page of a
    document with that role; workbook cells in the same sheet and row (exact cell if stored)."""
    import re, sqlite3
    cells = [k for k in key if k.get("type") == "cell"]
    if not cells:
        return None
    c = sqlite3.connect(str(db_path))
    run_id = run_id or c.execute("SELECT MAX(id) FROM run").fetchone()[0]
    by_role, read = {}, [0, 0]
    hit = 0
    for k in cells:
        role = k.get("doc_role")
        if k.get("sheet"):
            row = re.sub(r"\D", "", str(k.get("cell") or ""))
            q = ("SELECT f.value, e.cell FROM fact f JOIN extract e ON e.id=f.extract_id JOIN document d ON d.id=e.doc_id"
                 " WHERE d.run_id=? AND d.role=? AND e.sheet=? AND e.extractor NOT IN " + NON_TABLE)
            vals = [v for v, cell in c.execute(q, (run_id, role, k["sheet"]))
                    if cell and (cell == k.get("cell") or re.sub(r"\D", "", cell.split(":")[0]) == row)]
        else:
            q = ("SELECT f.value FROM fact f JOIN extract e ON e.id=f.extract_id JOIN document d ON d.id=e.doc_id"
                 " WHERE d.run_id=? AND d.role=? AND e.page=? AND e.extractor NOT IN " + NON_TABLE)
            vals = [v for (v,) in c.execute(q, (run_id, role, k.get("page")))]
        ok = any(_same(v, k.get("value")) for v in vals)
        hit += ok
        r = by_role.setdefault(role, [0, 0]); r[0] += ok; r[1] += 1
        if vals:   # the page/sheet holds table values SAMANVAY stored: the cell was in scope
            read[0] += ok; read[1] += 1
    return {"overall": _rate(hit, len(cells)), "in_read_tables": _rate(*read),
            "by_role": {r: _rate(x, n) for r, (x, n) in sorted(by_role.items())}}


def _label_in(row, label):
    """True when one of a stored row's two leading cells carries the key's row label (serial number, code or
    description): a quantity elsewhere in the row that happens to equal a serial number does not count."""
    t = _norm(label)[1]
    return any(_same(x, label) or (len(t) > 3 and t in _norm(x)[1]) for x in row)


def cells_captured(key, db_path, run_id=None):
    """Share of S5 PDF key cells whose printed value is among the table cells SAMANVAY read (table_cell: every cell
    of every schedule table, named in a fact or not) on the same page of a document with that role, in a stored row
    whose leading cells carry the key's row label (when the key gives one). Reported apart from cell_accuracy (cells read
    into named values), never merged. None without PDF key cells or table_cell."""
    import sqlite3
    cells = [k for k in key if k.get("type") == "cell" and not k.get("sheet")]
    if not cells:
        return None
    c = sqlite3.connect(str(db_path))
    try:
        run_id = run_id or c.execute("SELECT MAX(id) FROM run").fetchone()[0]
        rows = c.execute("SELECT COALESCE(p.role, d.role), t.page, t.doc_id, t.tpage, t.tbl, t.row_no, t.col_no, t.text, t.num"
                         " FROM table_cell t JOIN document d ON d.id=t.doc_id"
                         " LEFT JOIN page p ON p.doc_id=t.doc_id AND p.no=t.page WHERE d.run_id=?", (run_id,)).fetchall()
    except sqlite3.OperationalError:   # a store from before table_cell existed
        return None
    finally:
        c.close()
    table_rows, on_page = {}, {}
    for role, page, *row_id, col, text, num in rows:
        lead = table_rows.setdefault(tuple(row_id), {})
        lead[col] = text
        on_page.setdefault((role, page), []).append((tuple(row_id), text, num))
    by_role, hit = {}, 0
    for k in cells:
        label = k.get("row_label")
        ok = any((_same(text, k.get("value")) or (num is not None and _same(num, k.get("value"))))
                 and (not label or _label_in([t for col, t in sorted(table_rows[rid].items())[:2]], label))
                 for rid, text, num in on_page.get((k.get("doc_role"), k.get("page")), ()))
        hit += ok
        r = by_role.setdefault(k.get("doc_role"), [0, 0]); r[0] += ok; r[1] += 1
    return {"overall": _rate(hit, len(cells)), "by_role": {r: _rate(x, n) for r, (x, n) in sorted(by_role.items())}}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="eval/score.py")
    ap.add_argument("--key", required=True); ap.add_argument("--adj"); ap.add_argument("--run", required=True)
    ap.add_argument("--out"); ap.add_argument("--tol-m", type=float, default=50)
    a = ap.parse_args(argv)
    run, db = Path(a.run), None
    if run.is_dir():   # a run folder: findings.jsonl + the run's SQLite database
        db = next(iter(sorted(run.glob("*.db"))), None)
        run = run / "findings.jsonl"
    key = read_jsonl(a.key)
    m = score([k for k in key if k.get("type", "discrepancy") == "discrepancy"], read_jsonl(run), read_jsonl(a.adj) if a.adj else None, a.tol_m)
    if db is not None:
        m["cells"] = cell_accuracy(key, db)
        m["cells_captured"] = cells_captured(key, db)
    if a.out:
        Path(a.out).write_text(json.dumps(m, indent=1), encoding="utf-8")
    o = m["overall"]
    for k in ("precision", "recall", "abstention"):
        print(f"{k}={o[k]['x']}/{o[k]['n']}")
    print(f"false_critical={o['false_critical']}")
    if m.get("cells"):
        cl = m["cells"]
        print(f"cells={cl['overall']['x']}/{cl['overall']['n']} cells_in_read_tables={cl['in_read_tables']['x']}/{cl['in_read_tables']['n']}")
    if m.get("cells_captured"):
        cc = m["cells_captured"]["overall"]
        print(f"cells_captured={cc['x']}/{cc['n']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
