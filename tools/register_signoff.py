"""Clause-register sign-off for rows cited by MUST rules (T-37).

register_signoff.py --list                      rows cited by MUST rules and their status
register_signoff.py --sign R025 R026 --note "..."   confirmed against source URL + page: signed_off_by/at set
register_signoff.py --downgrade R040 --note "..."   could not confirm: status UNVERIFIED (rule drops to Advisory)
register_signoff.py --check [--expect 'must_rows_signed_pct>=90']
Signing never changes a value; values are edited by hand only after re-reading the source.
"""
import argparse, csv, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from samanvay.agg import evaluate, fmt  # noqa: E402
from samanvay.rules.engine import REGISTER, RULESET, load_rules  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def must_ids(ruleset=RULESET, register=REGISTER):
    rules, _ = load_rules(ruleset, register)
    return sorted({c for r in rules if r["moscow"] == "MUST" for c in r["clause_ids"]})


def read(register):
    with open(register, newline="", encoding="utf-8") as f:
        rd = csv.DictReader(f)
        return rd.fieldnames, list(rd)


def write(register, cols, rows):
    with open(register, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols); w.writeheader(); w.writerows(rows)


def stats(register=REGISTER, ruleset=RULESET):
    ids = set(must_ids(ruleset, register))
    rows = [r for r in read(register)[1] if r["id"] in ids]
    signed = sum(r["status"] == "VERIFIED" and bool(r["signed_off_by"].strip()) for r in rows)
    return {"must_rows": len(rows), "must_rows_signed": signed,
            "must_rows_unverified": sum(r["status"] != "VERIFIED" for r in rows),
            "must_rows_signed_pct": round(100.0 * signed / len(rows), 2) if rows else 0.0}


def update(register, ids, note, downgrade=False, by="agent-verified"):
    cols, rows = read(register)
    now = datetime.now(IST).isoformat(timespec="minutes")
    todo = set(ids)
    for r in rows:
        if r["id"] not in todo:
            continue
        todo.discard(r["id"])
        if downgrade:
            r["status"], r["signed_off_by"], r["signed_off_at"] = "UNVERIFIED", "", ""
        elif r["status"] != "VERIFIED":
            raise SystemExit(f"{r['id']} is {r['status']}: fix the row from its source first, then sign")
        else:
            r["signed_off_by"], r["signed_off_at"] = by, now
        tag = f"{'downgraded' if downgrade else by} {now[:10]}: {note}"
        r["notes"] = f"{r['notes']} | {tag}" if r["notes"] else tag
    if todo:
        raise SystemExit(f"unknown ids: {sorted(todo)}")
    write(register, cols, rows)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="register_signoff.py")
    ap.add_argument("--register", default=str(REGISTER)); ap.add_argument("--ruleset", default=str(RULESET))
    ap.add_argument("--list", action="store_true"); ap.add_argument("--check", action="store_true")
    ap.add_argument("--sign", nargs="+"); ap.add_argument("--downgrade", nargs="+"); ap.add_argument("--note", default="")
    ap.add_argument("--expect", action="append", default=[])
    a = ap.parse_args(argv)
    if a.sign or a.downgrade:
        if not a.note:
            raise SystemExit("--note is required (what was checked: page, value, unit, applicability)")
        update(a.register, a.sign or a.downgrade, a.note, downgrade=bool(a.downgrade))
    if a.list:
        ids = set(must_ids(a.ruleset, a.register))
        for r in read(a.register)[1]:
            if r["id"] in ids:
                print(f"{r['id']} {r['code']}-{r['edition']} {r['clause_table']} | {r['parameter']} = {r['value']} "
                      f"{r['unit']} | {r['source_page']} | {r['status']} | {r['signed_off_by'] or '-'}")
    if a.check or a.expect:
        s = stats(a.register, a.ruleset)
        for k, v in s.items():
            print(f"{k}={fmt(v)}")
        failed = evaluate(s, a.expect)
        for f in failed:
            print(f"EXPECT FAILED: {f}", file=sys.stderr)
        return 1 if failed else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
