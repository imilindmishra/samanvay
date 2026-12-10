# Sample outputs (synthetic package)

Produced by SAMANVAY from the synthetic DPR package `tests/fixtures/synth_v1/` (no real project data), before officer review, so every item is marked "Machine-generated: pending officer review".

| File | What it is |
|---|---|
| `observation_register_run1_draft.xlsx` | Observation register: one row per finding, both sides with document, page or cell and value, the clause, and columns for the officer's verdict and remarks |
| `observation_letter_run1_draft.docx` | Observation letter to the consultant, grouped by severity |
| `committee_summary_run1_draft.pdf` | One-page summary for the committee |
| `coverage_run1.csv` | What was read, per document and page |
| `report_run1_draft.html` | Self-contained report: every finding with its evidence crops embedded; opens offline in any browser |

The evidence pack (a zip of the same crops as image files) is produced by the same command and is not copied here, since the HTML report already embeds every crop.

Regenerate: `python tools/demo_setup.py --input tests/fixtures/synth_v1 --out data/demo`.
