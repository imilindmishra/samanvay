"""Adjudication kit: build blind worksheets from a run, merge verdicts, measure agreement.

  worksheet --db RUN.db --ids 12,15 | --rules C09,C12 | --unjudged BASE_ADJ [--base-db BASE.db] [--sample-extra N]
            --sample DIR --out private/labels/NAME.jsonl
  kappa     A.jsonl B.jsonl              Cohen's kappa and raw agreement on the findings both judged
  inherit   --db RUN.db --base-db BASE.db --base-adj ADJ.jsonl --out ADJ_INHERITED.jsonl
            verdicts carried over to findings with the same rule and key (identity without chainage)

Worksheets carry the finding text and its source locations only: no earlier verdicts, no code.
"""
import argparse, json, random, sqlite3, sys
from pathlib import Path


def _c(db):
    c = sqlite3.connect(str(db)); c.row_factory = sqlite3.Row
    return c


def ident(fp):
    """rule|key of a fingerprint (the chainage part and any #n suffix dropped)."""
    rule, _, rest = (fp or "").partition("|")
    return rule + "|" + rest.rsplit("|", 1)[0]


def identities(db, run_id=None):
    c = _c(db)
    run_id = run_id or c.execute("SELECT MAX(id) FROM run").fetchone()[0]
    return {r["id"]: ident(r["fingerprint"]) for r in c.execute(
        "SELECT id, fingerprint FROM finding WHERE run_id=? AND status='FINDING'", (run_id,))}


def _chain(m):
    return None if m is None else f"{int(m) // 1000}+{int(m) % 1000:03d}"


def worksheet_lines(db, ids, sample):
    c = _c(db)
    out = [{"header": f"sample folder: {sample} (paths in 'file' are relative to it)"}]
    for fid in ids:
        f = c.execute("SELECT f.*, r.family FROM finding f JOIN rule r ON r.id=f.rule_id WHERE f.id=?", (fid,)).fetchone()
        src = [{"file": e["rel_path"], "role": e["source_role"], "page": e["page"], "sheet": e["sheet"],
                "cell": e["cell"], "text": (e["text"] or "")[:300]} for e in c.execute(
            "SELECT d.rel_path, fa.source_role, ex.page, ex.sheet, ex.cell, ex.text FROM evidence ev"
            " JOIN fact fa ON fa.id=ev.fact_id LEFT JOIN extract ex ON ex.id=fa.extract_id"
            " LEFT JOIN document d ON d.id=ex.doc_id WHERE ev.finding_id=? ORDER BY fa.id", (fid,))]
        out.append({"finding_id": fid, "rule_id": f["rule_id"], "family": f["family"], "severity": f["severity"],
                    "message": f["message"], "observed": f["observed_value"], "required": f["required_value"],
                    "chainage": _chain(f["key_chainage_m"]), "sources": src})
    return out


def kappa(a, b):
    """(n, agreement, kappa) over finding ids judged in both; verdict categories as given."""
    common = sorted(set(a) & set(b))
    n = len(common)
    if not n:
        return 0, None, None
    po = sum(a[i] == b[i] for i in common) / n
    cats = {a[i] for i in common} | {b[i] for i in common}
    pe = sum((sum(a[i] == k for i in common) / n) * (sum(b[i] == k for i in common) / n) for k in cats)
    return n, round(po, 3), (round((po - pe) / (1 - pe), 3) if pe < 1 else 1.0)


def read_verdicts(path):
    return {d["finding_id"]: d["verdict"] for d in map(json.loads, Path(path).read_text().splitlines()) if "verdict" in d}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="eval/adjudicate_kit.py")
    sp = ap.add_subparsers(dest="cmd", required=True)
    w = sp.add_parser("worksheet")
    w.add_argument("--db", required=True); w.add_argument("--sample", required=True); w.add_argument("--out", required=True)
    w.add_argument("--ids"); w.add_argument("--rules"); w.add_argument("--unjudged"); w.add_argument("--base-db")
    w.add_argument("--sample-extra", type=int, default=0); w.add_argument("--seed", type=int, default=2026)
    k = sp.add_parser("kappa"); k.add_argument("a"); k.add_argument("b")
    i = sp.add_parser("inherit")
    i.add_argument("--db", required=True); i.add_argument("--base-db", required=True)
    i.add_argument("--base-adj", required=True); i.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "kappa":
        n, po, kap = kappa(read_verdicts(a.a), read_verdicts(a.b))
        print(f"both={n} agreement={po} kappa={kap}")
        return 0
    if a.cmd == "inherit":
        base = {ident_: v for fid, v in read_verdicts(a.base_adj).items()
                for ident_ in [identities(a.base_db).get(fid)] if ident_}
        new = identities(a.db)
        rows = [{"finding_id": fid, "verdict": base[idt], "reason": "inherited (same rule and key)"}
                for fid, idt in sorted(new.items()) if idt in base]
        Path(a.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
        print(f"findings={len(new)} inherited={len(rows)} unjudged={len(new) - len(rows)}")
        return 0
    ids = identities(a.db)
    chosen = []
    if a.ids:
        chosen = [int(x) for x in a.ids.split(",")]
    if a.rules:
        want = set(a.rules.split(","))
        chosen += [fid for fid, idt in ids.items() if idt.split("|")[0] in want]
    if a.unjudged:
        judged = {identities(a.base_db).get(fid) for fid in read_verdicts(a.unjudged)} if a.base_db else set(read_verdicts(a.unjudged))
        chosen += [fid for fid, idt in ids.items() if (idt if a.base_db else fid) not in judged]
    rest = sorted(set(ids) - set(chosen))
    chosen = sorted(set(chosen)) + sorted(random.Random(a.seed).sample(rest, min(a.sample_extra, len(rest))))
    lines = worksheet_lines(a.db, chosen, a.sample)
    Path(a.out).write_text("".join(json.dumps(l) + "\n" for l in lines))
    print(f"worksheet={a.out} findings={len(lines) - 1}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
