# Rules: how to write one

Engine: `samanvay/rules/engine.py` (API summary in its docstring). Rule pack: `rules/ruleset.toml`. Clause values: `rules/clause_register.csv` only. Severity: `rules/severity_rubric.md`.

## 1. The TOML entry (already stubbed for every MUST check; edit only your own blocks)
```toml
[[rule]]
id = "C14"                                   # unique; second rule for a check: "C24-BOQ", "C04-GAD"
family = "DIMENSION"                         # eval family (matching in eval/score.py)
title = "Clearances at VUP/LVUP/SVUP and overpasses vs IRC:SP:84"
fn = "samanvay.rules.structure:c14_clearances"
severity = "Critical"                        # default when it FINDs; engine caps it (below)
deviation_key = "clearance"                  # optional: Sch D deviation facts with this attribute turn FINDING -> PASS
needs = ["structure.vertical_clearance_m"]   # optional: missing facts -> one NOT_VERIFIABLE
explain = "plain engineer words: what is compared with what"
action = "Provide at least {required} at the structure at {chainage} (DPR: {observed}) ..."
[rule.params]
vup_vertical_m = { clause = "R043", part = 0 }   # code value: ALWAYS from a register row ("5.5 / 20" -> part 0)
match_tol_m = 50                                 # literal = internal tolerance only, never a code value
```
Rules without a code clause state `basis = "Internal consistency (...)"`. Cite extra rows with `clause_ids = ["R489"]`.

## 2. The function
```python
from samanvay.rules.engine import finding, passed, not_verifiable, NotVerifiable

def c14_clearances(ctx):
    need = ctx.param("vup_vertical_m")                       # 5.5 from R043; NotVerifiable if empty
    for f in ctx.require("structure", "vertical_clearance_m", role="SCHEDULE_B"):
        key = f"vertical_clearance_m:{f['key_struct']}"      # "<attribute>:<identity>", no values
        got = ctx.num(f)
        if got is None:
            yield not_verifiable("clearance not numeric", key=key, chainage_m=f["key_chainage_m"], evidence=[f["id"]])
        elif got < need:
            yield finding(f"VUP vertical clearance {got} m is below the minimum", observed=f"{got} m",
                          required=f">= {need} m", evidence=[f["id"]], chainage_m=f["key_chainage_m"], key=key)
        else:
            yield passed(key=key, chainage_m=f["key_chainage_m"], evidence=[f["id"]])
```
- `ctx.facts(entity, attribute, role)` / `ctx.require(...)`: fact rows of this run (`id, value, unit, key_chainage_m, key_struct, source_role, doc_role, page, bbox, sheet, cell, text, confidence`).
- `ctx.num(row_or_text)` -> float or None. `ctx.param(name)`, `ctx.params`, `ctx.clause(id)`, `ctx.deviation(key, chainage_m)`.
- Evidence: fact ids, or `(fact_id, side)` pairs (`"A"`/`"B"`, `"schedule_b"`/`"estimate"`) for cross-document findings — always give both sides.
- `severity="Critical"` on an outcome overrides the TOML default (e.g. C03 missing from estimate); `clauses=["R025"]` narrows the rows relied on (cap is computed on those).
- Count examined items: yield a PASS per item, or `ctx.examined += n`. A rule that yields nothing becomes NOT_VERIFIABLE "no items to examine".
- `raise NotVerifiable("reason")` anywhere ends the rule with that reason. Other exceptions are caught and reported as crashed (NOT_VERIFIABLE "rule error").

## 3. What the engine does for you
- FINDING must have message + observed + required (else counted as a crash). `required_value` is stored as `"<required> — <citation>"`, e.g. `>= 5.5 m — IRC:SP:84-2019 cl 2.10.2 [R043, VERIFIED, agent-verified]`.
- Severity capped to Advisory if any relied-on row is not VERIFIED + signed off (T-37); Critical on drawing-only evidence -> Major.
- `action` filled from the template; label "Machine-generated: pending officer review"; `rule_stat` row; fingerprint `"<rule_id>|<key>|<chainage>"` (revision diff, T-47); deterministic order; rerun on the same run replaces that rule's rows.
- Schedule D deviation facts (T-11 contract): `entity="deviation"`, `attribute=<deviation_key>` (`radius`, `gradient`, `clearance`, `cross_section`, `row`, `design_speed`, ...), `chainage_m` = location (None = whole project; covers +/- 100 m), `source_role="SCHEDULE_D"`.

## 4. Testing a rule
Build facts in memory (`samanvay.db.connect(":memory:")`, `insert_run`, `insert_document(run_id=...)`, `add_fact`), then
`engine.run_rules(c, run_id, only=["C14"])` and read `finding` / `rule_stat`. See `tests/test_engine.py`.
CLI: `python -m samanvay.rules.engine --list` (implemented? capped?) · `--db X.sqlite --run N [--only C14]`.
