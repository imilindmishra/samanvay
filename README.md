# SAMANVAY — DPR consistency and compliance checker

SAMANVAY reads a complete Detailed Project Report package (technical schedules A–D, TCS schedule and
drawings, plan & profile, GADs, reports, cost estimate, curve report, alignment KMZ), joins every fact
by design chainage, checks it against a verified clause register, and shows each finding with evidence
from both sources for officer review. Every finding is labelled "Machine-generated: pending officer review".

SAMANVAY makes no cloud calls and uses no cloud AI.

## Quick start (local)
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m samanvay run PATH/TO/PACKAGE --db runs/demo/samanvay.db
.venv/bin/python -m samanvay serve --port 8765      # http://127.0.0.1:8765
```
Docker: see `deploy/README.md`.

## Layout
- `samanvay/` — package (ingest, extractors, rules engine, web app)
- `rules/` — TOML rule pack and clause register
- `eval/` — scoring, mutation suite, generalisation runs
- `tools/` — hygiene gate, packaging, smoke test
- `tests/` — unittest suite and synthetic fixtures
- `private/` — sample-derived outputs only; never packaged

Licence: Apache-2.0 (see LICENSE, NOTICE).
