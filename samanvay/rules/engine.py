"""SAMANVAY rule engine (T-19): rules as data, thresholds only from the clause register.

RULE-FUNCTION API (follow exactly; full worked example in samanvay/rules/README.md)
--------------------------------------------------------------------------------
A rule is an entry in rules/ruleset.toml plus a plain function `fn(ctx)` named by its `fn`
key ("samanvay.rules.<family>:<function>"). The function returns or yields Outcomes:

    from samanvay.rules.engine import finding, passed, not_verifiable, NotVerifiable

    def c14_clearance(ctx):
        need = ctx.param("vup_vertical_m")                    # value from a register row
        for f in ctx.require("structure", "vertical_clearance_m", role="SCHEDULE_B"):
            got = ctx.num(f)
            if got is None:
                yield not_verifiable("clearance not numeric", key=f"vertical_clearance_m:{f['key_struct']}",
                                     chainage_m=f["key_chainage_m"], evidence=[f["id"]]); continue
            if got < need:
                yield finding(f"VUP vertical clearance {got} m below minimum", observed=f"{got} m",
                              required=f">= {need} m", evidence=[f["id"]], chainage_m=f["key_chainage_m"],
                              key=f"vertical_clearance_m:{f['key_struct']}")
            else:
                yield passed(key=f"vertical_clearance_m:{f['key_struct']}", chainage_m=f["key_chainage_m"])

ctx (one per rule per run):
  ctx.params / ctx.param(name)  params from TOML; `{clause="R043", part=0}` resolves to the register value
                                (number if numeric). ctx.param raises NotVerifiable when the value is missing.
  ctx.facts(entity, attribute, role)   fact rows of this run (sqlite Row; same columns as db.facts_for:
                                id, value, unit, key_chainage_m, key_struct, doc_role, page, bbox, text, ...)
  ctx.require(entity, attribute, role) like facts() but raises NotVerifiable("missing input: ...") if empty
  ctx.num(row_or_text)          float or None ("2,500", ">= 5.5 m" -> 2500.0, 5.5)
  ctx.deviation(key, chainage_m) the Schedule D deviation fact covering it (dict; "permitted" = {element: m}
                                read from the entry's text, e.g. {"paved_shoulder_m": 1.5}; {} when it states none), or None
  ctx.clause(id)                register row (dict)
  ctx.examined += n             items looked at when you do not yield a PASS per item
  ctx.rule, ctx.run_id, ctx.c   rule entry (dict), run id, sqlite connection
Outcome fields: status, message, observed, required, evidence (fact ids or (fact_id, side) pairs),
  chainage_m, key ("<attribute>" or "<attribute>:<identity>", stable across revisions, no values),
  reason, severity (override of the TOML default), clauses (register ids relied on; default: all the rule's),
  deviation_checked (True: the rule already weighed the Schedule D deviation; the engine does not turn it to PASS).
`raise NotVerifiable(reason)` anywhere ends the rule with one NOT_VERIFIABLE outcome.

The engine enforces: FINDING needs message + observed + required; severity capped to Advisory if any
relied-on clause is not VERIFIED + signed off; Critical never on drawing-only evidence (-> Major);
FINDING inside a Schedule D deviation (rule key `deviation_key`) -> PASS; missing `needs` facts ->
NOT_VERIFIABLE; rule exceptions -> NOT_VERIFIABLE (counted as crashed); missing fn -> not_implemented;
every row labelled "Machine-generated: pending officer review"; rule_stat per rule; deterministic order
and fingerprint "<rule_id>|<key or message>|<chainage or ->".
"""
import argparse, csv, hashlib, importlib, json, re, sys, tomllib
from dataclasses import dataclass, field
from pathlib import Path

from samanvay import LABEL, db, docnames
from samanvay.chainage import format_ch

ROOT = Path(__file__).resolve().parents[2]
RULESET = ROOT / "rules" / "ruleset.toml"
REGISTER = ROOT / "rules" / "clause_register.csv"
SEVERITIES = ("Advisory", "Minor", "Major", "Critical")
STATUSES = ("FINDING", "PASS", "NOT_VERIFIABLE")
DRAWING_ROLES = {"GAD", "PLAN_PROFILE", "TCS_DRAWINGS", "ROAD_FURNITURE"}
DEVIATION_TOL_M = 100  # internal: a Sch D deviation at chainage X covers X +/- this


class NotVerifiable(Exception):
    """Raise from a rule to report it cannot be verified (reason = message)."""


@dataclass
class Outcome:
    status: str
    message: str = ""
    observed: object = None
    required: object = None
    evidence: list = field(default_factory=list)
    chainage_m: int | None = None
    key: str = ""
    reason: str = ""
    severity: str | None = None
    clauses: list | None = None
    confidence: float = 1.0
    deviation_checked: bool = False


def finding(message, observed, required, evidence=(), **kw):
    return Outcome("FINDING", message, observed, required, list(evidence), **kw)


def passed(message="", evidence=(), **kw):
    return Outcome("PASS", message, evidence=list(evidence), **kw)


def not_verifiable(reason, evidence=(), **kw):
    return Outcome("NOT_VERIFIABLE", kw.pop("message", reason), evidence=list(evidence), reason=reason, **kw)


_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def num(v):
    if v is None:
        return None
    if not isinstance(v, (str, int, float)):
        v = v["value"]
    if isinstance(v, (int, float)):
        return float(v)
    m = _NUM.search(str(v).replace(",", ""))
    return float(m.group()) if m else None


# ---------- register and ruleset ----------
def load_register(path=REGISTER):
    with open(path, newline="", encoding="utf-8") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def clause_ok(row):
    return bool(row) and row.get("status") == "VERIFIED" and bool((row.get("signed_off_by") or "").strip())


def citation(row):
    st = row.get("status", "?") + (f", {row['signed_off_by']}" if (row.get("signed_off_by") or "").strip() else "")
    return f"{row['code']}-{row['edition']} cl {row['clause_table']} [{row['id']}, {st}]"


def _resolve_param(name, spec, reg):
    if not (isinstance(spec, dict) and "clause" in spec):
        return spec, None
    row = reg.get(spec["clause"])
    if row is None:
        raise ValueError(f"param {name}: register row {spec['clause']} not found")
    raw = (row.get("value") or "").strip()
    if "part" in spec:
        parts = [p.strip() for p in raw.split("/")]
        raw = parts[spec["part"]] if spec["part"] < len(parts) else ""
    if not raw:
        return None, row["id"]
    n = num(raw)
    return (n if n is not None and re.fullmatch(r"[<>=≥≤\s]*-?[\d.,]+\s*%?", raw) else raw), row["id"]


def load_rules(ruleset=RULESET, register=REGISTER):
    data = tomllib.loads(Path(ruleset).read_text(encoding="utf-8"))
    reg = load_register(register)
    rules = []
    for r in data.get("rule", []):
        params, cited = {}, list(r.get("clause_ids", []))
        for k, v in r.get("params", {}).items():
            params[k], cid = _resolve_param(k, v, reg)
            if cid:
                cited.append(cid)
        for cid in cited:
            if cid not in reg:
                raise ValueError(f"rule {r['id']}: clause {cid} not in register")
        if r.get("severity", "Major") not in SEVERITIES:
            raise ValueError(f"rule {r['id']}: bad severity {r.get('severity')}")
        rules.append({"severity": "Major", "needs": [], "explain": "", "action": "", "basis": "",
                      "version": "1", "moscow": "MUST", **r, "params": params, "clause_ids": sorted(set(cited))})
    ids = [r["id"] for r in rules]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate rule ids in ruleset")
    return sorted(rules, key=lambda r: r["id"]), reg


def ruleset_sha(ruleset=RULESET, register=REGISTER):
    return hashlib.sha256(Path(ruleset).read_bytes() + Path(register).read_bytes()).hexdigest()


def resolve_fn(path):
    mod, _, name = path.partition(":")
    try:
        return getattr(importlib.import_module(mod), name)
    except (ImportError, AttributeError):
        return None


# ---------- context ----------
_FACTS_Q = ("SELECT f.*, e.doc_id, e.page, e.bbox, e.sheet, e.cell, e.section, e.extractor, e.agreement, e.text,"
            " d.role AS doc_role, d.rel_path FROM fact f LEFT JOIN extract e ON e.id=f.extract_id"
            " LEFT JOIN document d ON d.id=e.doc_id WHERE (d.run_id=? OR d.run_id IS NULL)")


class Ctx:
    def __init__(self, c, run_id, rule, register):
        self.c, self.run_id, self.rule, self.register = c, run_id, rule, register
        self.params = rule["params"]
        self.examined = 0

    def facts(self, entity=None, attribute=None, role=None):
        q, args = _FACTS_Q, [self.run_id]
        for col, v in (("f.entity", entity), ("f.attribute", attribute), ("f.source_role", role)):
            if v is not None:
                q += f" AND {col}=?"; args.append(v)
        return self.c.execute(q + " ORDER BY f.key_chainage_m, f.id", args).fetchall()

    def require(self, entity, attribute=None, role=None):
        rows = self.facts(entity, attribute, role)
        if not rows:
            raise NotVerifiable(f"missing input: {entity}.{attribute or '*'}" + (f" ({role})" if role else ""))
        return rows

    def param(self, name):
        v = self.params.get(name)
        if v is None:
            raise NotVerifiable(f"no register value for threshold '{name}'")
        return v

    num = staticmethod(num)

    def clause(self, cid):
        return self.register[cid]

    def deviation(self, key, chainage_m=None):
        for d in self.facts("deviation", key, "SCHEDULE_D") or self.facts("deviation", key):
            ch = d["key_chainage_m"]
            if ch is None or (chainage_m is not None and abs(ch - chainage_m) <= DEVIATION_TOL_M):
                return {**dict(d), "permitted": {r["attribute"]: num(r["value"]) for r in self.c.execute(
                    "SELECT attribute, value FROM fact WHERE entity='deviation_value' AND extract_id=?",
                    (d["extract_id"],))}}
        return None


ACRONYMS = {"KMZ", "TCS", "GAD", "BOQ", "PPT", "PATSC", "ROW"}


def readable_key(key):
    """Internal key "span_arrangement:MNB@21640" -> "span arrangement of MNB at 21+640" for officer-facing text."""
    import re
    if not key:
        return ""
    attr, _, ident = str(key).partition(":")
    words = re.sub(r"_m$", "", attr).replace("_", " ")
    if not ident:
        return words
    m = re.fullmatch(r"([A-Za-z]+)@(\d+(?:\.\d+)?)", ident)
    if m:
        ident = f"{m.group(1)} at {format_ch(float(m.group(2)))}"
    else:
        ident = re.sub(r"\b([A-Z]+(?:_[A-Z]+)+)\b", lambda r: " ".join(w if w in ACRONYMS else w.title() for w in r.group(1).split("_")),
                       ident).replace(".", " ")
    return f"{words} of {ident}"


class _Safe(dict):
    def __missing__(self, k):
        return "{" + k + "}"


def _finalize(ctx, o):
    rule = ctx.rule
    if o.status not in STATUSES:
        raise ValueError(f"bad status {o.status!r}")
    ev = [(e, None) if isinstance(e, int) else (int(e[0]), e[1]) for e in o.evidence]
    if o.status == "FINDING":
        if not o.message or o.observed is None or o.required is None:
            raise ValueError("FINDING needs message, observed and required")
        dev = (ctx.deviation(rule["deviation_key"], o.chainage_m)
               if rule.get("deviation_key") and not o.deviation_checked else None)
        if dev is not None:
            o.status, o.reason = "PASS", f"permitted deviation listed in Schedule D (fact {dev['id']}): {o.message}"
            ev.append((dev["id"], "deviation"))
    clause_ids = rule["clause_ids"] if o.clauses is None else sorted(set(o.clauses))
    rows = [ctx.register[c] for c in clause_ids]
    basis = "; ".join(citation(r) for r in rows) or rule["basis"] or "Internal consistency"
    sev, notes = None, [o.reason] if o.reason else []
    if o.status == "FINDING":
        sev = o.severity or rule["severity"]
        weak = [r["id"] for r in rows if not clause_ok(r)]
        if weak and sev != "Advisory":
            sev = "Advisory"; notes.append(f"severity capped to Advisory: {', '.join(weak)} not VERIFIED+signed off")
        if sev == "Critical" and ev:
            roles = {r[0] for r in ctx.c.execute(
                f"SELECT f.source_role FROM fact f WHERE f.id IN ({','.join('?' * len(ev))})", [e[0] for e in ev])}
            if roles <= DRAWING_ROLES:
                sev = "Major"; notes.append("Critical not allowed on drawing-only evidence")
    ch = format_ch(o.chainage_m) if o.chainage_m is not None else "-"
    action = ""
    if o.status == "FINDING" and rule["action"]:
        action = rule["action"].format_map(_Safe(observed=o.observed, required=o.required, chainage=ch,
                                                 clause=basis, key=readable_key(o.key), message=o.message, **ctx.params))
    rd = docnames.readable          # officer-facing document names; the fingerprint keeps the role codes
    return {"status": o.status, "severity": sev, "confidence": o.confidence, "message": rd(o.message),
            "observed_value": None if o.observed is None else rd(str(o.observed)),
            "required_value": None if o.required is None else rd(f"{o.required} — {basis}"),
            "action": rd(action), "reason": rd("; ".join(notes) or None), "key_chainage_m": o.chainage_m,
            "fingerprint": f"{rule['id']}|{o.key or o.message}|{o.chainage_m if o.chainage_m is not None else '-'}",
            "label": LABEL, "evidence": ev}


def run_rule(c, run_id, rule, register, fn):
    """Run one rule; returns (finalized rows, crashed, examined)."""
    ctx = Ctx(c, run_id, rule, register)
    crashed = False
    try:
        missing = [n for n in rule["needs"] if not ctx.facts(*n.split(".", 1))]
        outs = [not_verifiable("missing input: " + ", ".join(missing))] if missing else list(fn(ctx) or [])
        if not outs:
            outs = [not_verifiable("no items to examine")]
        rows = [_finalize(ctx, o) for o in outs]
    except NotVerifiable as e:
        rows = [_finalize(ctx, not_verifiable(str(e)))]
    except Exception as e:  # rule bug: report, never stop the run
        crashed = True
        rows = [_finalize(ctx, not_verifiable(f"rule error: {type(e).__name__}: {e}"))]
    rows.sort(key=lambda r: (STATUSES.index(r["status"]), r["key_chainage_m"] if r["key_chainage_m"] is not None
                             else -1, r["fingerprint"], r["message"] or ""))
    seen = {}
    for r in rows:  # unique fingerprints within a run
        n = seen[r["fingerprint"]] = seen.get(r["fingerprint"], 0) + 1
        if n > 1:
            r["fingerprint"] += f"#{n}"
    examined = max(ctx.examined, sum(r["status"] != "NOT_VERIFIABLE" for r in rows))
    return rows, crashed, examined


def run_rules(c, run_id, ruleset=RULESET, register=REGISTER, only=None):
    """Run all rules (or ids/families in `only`) for a run; writes rule, finding, evidence, rule_stat."""
    rules, reg = load_rules(ruleset, register)
    sha = ruleset_sha(ruleset, register)
    c.execute("UPDATE run SET ruleset_sha=? WHERE id=?", (sha, run_id))
    s = {"rules": 0, "findings": 0, "passes": 0, "not_verifiable": 0, "crashed": 0, "not_implemented": [],
         "ruleset_sha": sha}
    for rule in rules:
        if only and rule["id"] not in only and rule["family"] not in only:
            continue
        s["rules"] += 1
        meta = {k: rule[k] for k in ("params", "severity", "explain", "action", "basis", "needs", "moscow", "fn")}
        db.insert_rule(c, id=rule["id"], family=rule["family"], version=str(rule["version"]),
                       clause_ids=rule["clause_ids"], params_json=meta, title=rule["title"])
        old = [r[0] for r in c.execute("SELECT id FROM finding WHERE run_id=? AND rule_id=?", (run_id, rule["id"]))]
        c.executemany("DELETE FROM evidence WHERE finding_id=?", [(i,) for i in old])
        c.execute("DELETE FROM finding WHERE run_id=? AND rule_id=?", (run_id, rule["id"]))
        c.execute("DELETE FROM rule_stat WHERE run_id=? AND rule_id=?", (run_id, rule["id"]))
        fn = resolve_fn(rule["fn"])
        if fn is None:
            s["not_implemented"].append(rule["id"])
            c.execute("INSERT INTO rule_stat VALUES (?,?,0,0,0,0)", (run_id, rule["id"]))
            continue
        rows, crashed, examined = run_rule(c, run_id, rule, reg, fn)
        s["crashed"] += crashed
        for r in rows:
            ev = r.pop("evidence")
            fid = db.insert_finding(c, run_id=run_id, rule_id=rule["id"], **r)
            for fact_id, side in ev:
                db.insert_evidence(c, finding_id=fid, fact_id=fact_id, side=side)
        n = {st: sum(r["status"] == st for r in rows) for st in STATUSES}
        s["findings"] += n["FINDING"]; s["passes"] += n["PASS"]; s["not_verifiable"] += n["NOT_VERIFIABLE"]
        c.execute("INSERT INTO rule_stat VALUES (?,?,?,?,?,?)",
                  (run_id, rule["id"], examined, n["FINDING"], n["PASS"], n["NOT_VERIFIABLE"]))
    c.commit()
    return s


def export_jsonl(c, run_id, path=None):
    """Findings of a run in the eval/score.py format; writes JSONL if path is given, returns the list."""
    out = []
    for f in c.execute("SELECT f.*, r.family FROM finding f JOIN rule r ON r.id=f.rule_id WHERE f.run_id=?"
                       " ORDER BY f.id", (run_id,)).fetchall():
        key = f["fingerprint"].split("|", 1)[1].rsplit("|", 1)[0] if f["fingerprint"] else ""
        attr, _, ident = key.partition(":")
        locs = [{"doc_role": e["source_role"], "page": e["page"], "sheet": e["sheet"], "cell": e["cell"],
                 "chainage_m": e["key_chainage_m"], "struct": e["key_struct"]} for e in c.execute(
            "SELECT fa.source_role, fa.key_chainage_m, fa.key_struct, ex.page, ex.sheet, ex.cell FROM evidence ev JOIN fact fa"
            " ON fa.id=ev.fact_id LEFT JOIN extract ex ON ex.id=fa.extract_id WHERE ev.finding_id=?"
            " ORDER BY fa.id", (f["id"],))]
        out.append({"finding_id": f["id"], "run_id": run_id, "rule_id": f["rule_id"], "family": f["family"],
                    "attribute": attr, "struct": ident or None, "status": f["status"], "severity": f["severity"],
                    "chainage_m": f["key_chainage_m"], "locations": locs})
    if path:
        Path(path).write_text("".join(json.dumps(o) + "\n" for o in out), encoding="utf-8")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="samanvay.rules.engine")
    ap.add_argument("--list", action="store_true", help="list rules, implementation and clause status")
    ap.add_argument("--db"); ap.add_argument("--run", type=int); ap.add_argument("--only", action="append")
    ap.add_argument("--ruleset", default=str(RULESET)); ap.add_argument("--register", default=str(REGISTER))
    a = ap.parse_args(argv)
    if a.list or not a.db:
        rules, reg = load_rules(a.ruleset, a.register)
        for r in rules:
            ok = all(clause_ok(reg[c]) for c in r["clause_ids"])
            print(f"{r['id']:8} {r['family']:12} {r['moscow']:6} {'impl' if resolve_fn(r['fn']) else 'TODO':4} "
                  f"{r['severity'] if ok else 'Advisory(cap)':13} {r['title']}")
        return 0
    s = run_rules(db.connect(a.db), a.run, a.ruleset, a.register, a.only)
    for k, v in s.items():
        print(f"{k}={len(v) if isinstance(v, list) else v}")
    return 1 if s["crashed"] else 0


if __name__ == "__main__":
    sys.exit(main())
