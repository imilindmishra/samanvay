# Brief for the blind labelling subagent (T-34)

You are an independent reviewer building a **blind answer key** for a highway DPR (Detailed Project Report) package. Your key will later be used to measure an automatic checker. You must not see that checker.

## What you may open
- The package (read-only): `/mnt/newvolume/VSCode_Projects/nhai/sample/` (15 files: Schedules A–D, TCS schedule, TCS drawings, plan & profile drawings, road-furniture drawings, main / pavement / traffic reports, cost-estimate workbook, curve-report workbook, PATSC presentation, alignment KMZ).
- Your worksheets and this brief: `/mnt/newvolume/VSCode_Projects/nhai/samanvay/private/labels/` (`BRIEF.md`, `TAXONOMY.md`, `S1_structures.md`, `S2_windows.json`, `S3_params.json`, `S4_bill_sheets.json`, `S5_cells.json`).
- `/mnt/newvolume/VSCode_Projects/nhai/research/eval_design.md` §2–3 (protocol; where it says "the human", you do it).

## What you must NOT open or run
- Anything else under `/mnt/newvolume/VSCode_Projects/nhai/samanvay/` (code, rules, tests, runs, docs, eval scripts other than this brief), anything under `/mnt/newvolume/VSCode_Projects/nhai/research/` except `eval_design.md`, and the files `PLAN.md`, `tasks/`, `BUILD_*`. Do not run `python -m samanvay` or any script you did not write yourself.
- You may write your own small helper scripts (PyMuPDF `pymupdf`, `pdfplumber`, `openpyxl` are installed in `/mnt/newvolume/VSCode_Projects/nhai/.venv/bin/python`) under `private/labels/work/` to read text, tables and cells. Open large PDFs (plan & profile ≈ 355 MB, road furniture ≈ 280 MB) one page at a time and close them; the machine has little free RAM; run one heavy process at a time.

## What to produce
`private/labels/key.jsonl`, one JSON object per line, schema in `eval/label_kit.py` docstring (copied here):
- **discrepancy** (S1–S4): `{"key_id":"K-0001","stratum":"S1","type":"discrepancy","family":…,"attribute":…,"locations":[{"doc_role":"SCHEDULE_B","page":23,"chainage_m":34250,"struct":"optional short id"}, {…second source…}],"values":["what source 1 says","what source 2 says"],"expected_severity":"Critical|Major|Minor|Advisory","confidence":"sure|likely","source":"blind","labeller":"agent-labeller","notes":"one line","created_at":"ISO time +05:30"}`. `family` and `attribute` MUST come from `TAXONOMY.md`. `doc_role` from: SCHEDULE_A, SCHEDULE_B, SCHEDULE_C, SCHEDULE_D, TCS_SCHEDULE, TCS_DRAWINGS, PLAN_PROFILE, ROAD_FURNITURE, GAD, MAIN_REPORT, PAVEMENT_REPORT, TRAFFIC_REPORT, COST_ESTIMATE, CURVE_REPORT, PATSC_PPT, ALIGNMENT_KMZ. Pages are 1-based PDF page numbers; chainage in metres (e.g. 34+250 → 34250); for workbooks use `"sheet"` and `"cell"` instead of `page`.
- **coverage** (S1–S4): one record per unit you checked, even when you found nothing: `{"key_id":…,"stratum":"S2","type":"coverage","unit":"W03 34+000–35+000","checked":true,"discrepancies":0}`.
- **cell** (S5): `{"key_id":…,"stratum":"S5","type":"cell","doc_role":"SCHEDULE_A","page":4,"row_label":"first cell of the row as printed","column":"column header as printed","value":"cell text exactly as printed"}` (workbooks: `"sheet"`, `"cell"`, and the cached value).

## Strata
- **S1** every structure in Schedule B: compare type, location, span arrangement, length, width with the cost estimate, plan & profile callouts, TCS schedule and any GAD sheets. One coverage record per structure; a discrepancy record per mismatch.
- **S2** ten 1-km windows (`S2_windows.json`): compare Schedule A/B/C items, TCS applicability ranges, curve-report entries and plan & profile sheet ranges inside each window.
- **S3** package parameters (`S3_params.json`): read each from every document that states it; record disagreements (CROSS-PARAM family) and one coverage record per parameter.
- **S4** three bill sheets (`S4_bill_sheets.json`): re-add quantity × rate = amount, sub-totals and the abstract roll-up; record arithmetic errors, overrides and broken formulas (BOQ family).
- **S5** 300 cells (`S5_cells.json` allocation and seed): transcribe exactly as printed.

## Rules
- Label only what you can see in the documents. Prefer "likely" over guessing; skip items you cannot read.
- Do not copy anything outside `private/labels/`. Write nothing about the package anywhere else.
- When finished, run `/mnt/newvolume/VSCode_Projects/nhai/.venv/bin/python /mnt/newvolume/VSCode_Projects/nhai/samanvay/eval/label_kit.py --validate /mnt/newvolume/VSCode_Projects/nhai/samanvay/private/labels/key.jsonl --expect 'strata==5'` (this one script is allowed) and fix any invalid lines.
- Reply with counts only: records per stratum, discrepancies per family, cells, and how long it took.
