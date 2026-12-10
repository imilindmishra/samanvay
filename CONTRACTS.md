# Internal contracts (read before adding a module)

All paths relative to `samanvay/` (the project root, `$ROOT`). Python 3.12+ stdlib + approved packages only.

## Store
- `samanvay/db.py` + `samanvay/schema.sql` (T-02). **Do not change existing columns**; new tables for the web app go in `samanvay/web/schema_app.sql`.
- Write facts with `db.add_fact(c, doc_id, entity, attribute, value, page=, bbox=[x0,y0,x1,y1], extractor=, agreement=, section=, sheet=, cell=, text=, chainage_m=, struct=, unit=, confidence=, source_role=)`.
  - `entity`: lowercase noun (`structure`, `row_width`, `carriageway`, `curve`, `boq_item`, `param`, `tcs_type`, `junction`, `facility`, `gad`, `alignment`, `deviation`, ...).
  - `attribute`: snake_case; numeric values in SI units (m, km/h, mm, ₹) with `unit` set.
  - `chainage_m`: design chainage in integer metres (`samanvay.chainage.parse`); `struct`: a stable structure key such as `MJB@12450` when known.
  - `source_role`: the document role (see roles below); always set it.
  - `text`: the short source string the value came from (for evidence). Sample-derived DBs live only under `private/` or `runs/`.
- Each extractor documents its vocabulary in a module-level `FACTS = {"entity.attribute": "meaning, unit"}` dict so rule authors can rely on it.

## Roles
`SCHEDULE_A..D, TCS_SCHEDULE, TCS_DRAWINGS, PLAN_PROFILE, ROAD_FURNITURE, GAD, MAIN_REPORT, PAVEMENT_REPORT, TRAFFIC_REPORT, COST_ESTIMATE, CURVE_REPORT, PATSC_PPT, ALIGNMENT_KMZ, UNKNOWN` (`samanvay.agg.ROLES`).

## Extractors
- Module `samanvay/extract/<name>.py` with `ROLES = {...}` (roles it reads) and `def extract(c, doc, path) -> dict` where `doc` is the `document` row and `path` the absolute file path. Returns numeric stats (counts). Never raises on bad input: catch, record a `NOT READ` stat, continue.
- Per-page time cap for heavy PDF work (`samanvay.tables.time_cap`).
- Runnable standalone for debugging: `python -m samanvay.extract.<name> --pdf FILE --summary` (key=value numbers, reuse `samanvay.agg.fmt`).

## Rules
- Engine, TOML pack and clause register: T-19 (`samanvay/rules/engine.py`, `rules/ruleset.toml`, `rules/clause_register.csv`). Rule functions live in `samanvay/rules/<family>.py` and return outcomes through the engine API (FINDING / PASS / NOT_VERIFIABLE with reason). Thresholds come only from the register.

## Probes (acceptance commands)
- `python -m samanvay.agg <probe>`: add probes in `samanvay/probes/<topic>.py` as `PROBES = {"name": fn}`; `fn(ns)` gets `ns.sample, ns.role, ns.task, ns.db, ns.out, ns.pdf, ns.project, ns.extra` and returns a dict of numbers. Do not edit `agg.py` except to fix a bug.

## Tests and fixtures
- `tests/test_<topic>.py`, stdlib `unittest`, runnable from `$ROOT` with `$PY -m unittest tests.test_<topic>`.
- Synthetic fixtures: `tests/fixtures/synth_v1/` (with defects, `planted.json`) and `tests/fixtures/synth_clean/` (T-04). Every binary fixture is listed in `tests/fixtures/MANIFEST.sha256` (hygiene gate).
- Never write the sample project number or sample file names into any file outside `private/`; `tools/hygiene_check.py --root . --sample-dir ../sample` must stay at `problems=0`.

## Paths
```
ROOT=/mnt/newvolume/VSCode_Projects/nhai/samanvay
PY=/mnt/newvolume/VSCode_Projects/nhai/.venv/bin/python
SAMPLE=/mnt/newvolume/VSCode_Projects/nhai/sample
PUB=$ROOT/public_pkgs
```
