# SAMANVAY

**Every disagreement in a highway DPR, found in two minutes, with the proof on screen.**

A Detailed Project Report is hundreds of pages across schedules, drawings, reports and a cost workbook.
The same bridge, chainage or cost appears in many of them, and they do not always agree. On NH-52, the
public tender documents list one bridge as 8.40 m wide in Schedule A and 8.45 m in Schedule B.

SAMANVAY reads the whole package, compares every document with every other and with the IRC and MoRTH
clauses, and gives the review officer a short list of findings. Each finding shows both sources side by
side, highlighted, with the clause it relies on. The officer accepts, modifies or rejects, and exports the
observation letter.

**Live demo:** https://8-231-81-202.sslip.io (opens without a login; see `docs/judges_quickstart.md`)

**Demo video:** https://youtu.be/2RnSlcqcswc

## Results on the reference DPR

Measured on the 15-file, 774-page DPR provided for the hackathon, on a 4-core laptop with no internet.

| What was measured | Result |
|---|---|
| Findings raised | 161 |
| Findings confirmed correct against the source pages | **161 of 161 (100%)** |
| Wrong Critical findings | 0 |
| Geometry problems in the answer key that were found | 4 of 4 |
| Estimate arithmetic problems in the answer key that were found | 9 of 10 |
| Planted errors caught (99 files, each altered with one error) | **96 of 99 (97%)** |
| Time to the first findings | **7.5 seconds** |
| Time for the whole package | **128 seconds** |
| Checks that crashed | 0 |
| Peak memory through the deployed site | 1.84 GiB |
| Repeat runs through the deployed site | 3 runs, the same 161 findings each time |

Accuracy figures are agent-labelled (independent subagent), measured on the final build after fixes
informed by error analysis on the same DPR. Method, confidence intervals and every scored run are in
`docs/technical.md`, section 5.

## What it does for NHAI

| The notice asks for | SAMANVAY |
|---|---|
| Extraction from reports, schedules, tables, drawings and estimates | Reads PDF, Excel, PowerPoint and KMZ. Every value keeps its page, cell or drawing position. |
| Validation of design parameters against IRC and MoRTH | Curve radius, superelevation, transition, gradient, widths and pavement checked against 468 verified clause values. |
| Schedule validation: chainages, structures, dimensions | Schedules A to D reconciled with drawings, estimate, report and presentation by chainage. |
| Completeness and consistency | Missing volumes, facilities listed in one document only, every mention of a figure compared, estimate arithmetic. |
| Structured observations | Value, clause, severity, suggested action and a link to the highlighted source, ready as a letter and a register. |

## Why it can be trusted

- **Deterministic verdicts.** 48 rules in 9 families decide every finding. AI reads the documents (neural
  OCR, run locally); it never decides a verdict.
- **Evidence for everything.** No finding appears without its source page or cell.
- **It abstains instead of guessing.** A value that cannot be read reliably is reported as not verifiable.
- **The officer decides.** Every finding is labelled "Machine-generated: pending officer review".
- **A review record that cannot be silently edited.** Each decision is chained to the one before it.
- **No cloud calls and no cloud AI.** Nothing leaves the server.

## Proven beyond one package

The same build, with no package-specific code, runs on three public tender packages:

- **NH-52:** finds the real Schedule A against Schedule B bridge-width conflict at km 194.825.
- **NH-515 Package 3:** 7 checks of GAD drawings against Schedule B; two runs give identical results.
- **NH-744A:** finds a drain row whose stated length is 100 m more than its chainages allow.

## Ready to deploy

- One Docker Compose file. Runs on NHAI's own server or a laptop.
- Rules and clause values are data files NHAI's standards team can edit, without a developer.
- 538 automated tests, all passing, including a browser walk-through at desktop and phone size.
- Open-source stack, Apache-2.0 licence.

## Try it

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m samanvay run PATH/TO/PACKAGE --db runs/demo/samanvay.db
.venv/bin/python -m samanvay serve --port 8765      # http://127.0.0.1:8765
```

Server install: `deploy/README.md`.

## Documents

- `docs/concept_note.pdf`: the idea, results and path to production
- `docs/technical.pdf`: architecture, rule families, measurement method and full results
- `docs/rule_catalogue.md`: every rule and the clause it cites
- `docs/judges_quickstart.md`: a 60-second path through the demo
- `docs/sample_outputs/`: observation register, letter and committee summary

Licence: Apache-2.0 (see LICENSE, NOTICE).
