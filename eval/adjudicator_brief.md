# Adjudicator brief (T-40)

You are an independent checker of a highway DPR review tool's findings. For each finding in the worksheet, decide from the **source documents themselves** whether the finding is a real discrepancy in the DPR package.

## You may open
- Your worksheet `private/labels/adjudication_worksheet_<n>.jsonl` (n given in your prompt): a header line, then one line per finding to judge.
- The DPR package files in the sample folder named in the worksheet header (PDF pages, XLSX cells, PPTX slides, KMZ), only to check the cited pages and cells and their immediate context. Open large PDFs one page at a time.
- `rules/clause_register.csv`: the code clauses a finding cites (value, clause, source page).
- This brief.

## You must not open
- The answer key or anything else under `private/labels/` other than your worksheet: `key.jsonl`, `key_freeze.json`, worksheets `S1`–`S5`, `BRIEF.md`, `spotchecks.csv`.
- The tool's source code (`samanvay/`, `rules/ruleset.toml`, `eval/`, `tests/`), its databases, logs or other run outputs (`private/final_run/`, `private/runs/`, `private/mutants/`).
- Anything on the internet.

## Worksheet line
```json
{"finding_id": 17, "rule_id": "C04", "family": "STRUCTURE", "severity": "Major",
 "message": "...", "observed": "...", "required": "... — IRC:SP:84-2019 cl ... [R043, VERIFIED, ...]",
 "chainage": "12+450", "sources": [{"file": "...", "page": 38, "sheet": null, "cell": null, "text": "..."}]}
```

## Verdicts
- **TP**: the documents really contain the discrepancy as stated (both sides read correctly, and the comparison is meaningful). A real discrepancy with a slightly wrong number in the message is still TP; say so in the reason.
- **FP**: the tool misread a value, matched the wrong items, compared things that should not be compared, cited a clause that does not apply, or the "discrepancy" is explained elsewhere in the package (e.g. a Schedule D deviation covering it).
- **UNSURE**: you cannot decide from the documents (illegible page, needs engineering judgement beyond the documents, conflicting context). Use it sparingly and say why.

Judge only what the finding claims. Severity, wording and the proposed action are not part of the verdict.

## Output
Append one JSON line per finding to `private/labels/adjudication_<n>.jsonl`:
```json
{"finding_id": 17, "verdict": "TP", "reason": "Sch B p.38 says 3x30 m; the estimate's bridge sheet row 112 says 2x30 m."}
```
`reason` is one line naming what you looked at. Judge every line of the worksheet, in order. Do not change earlier lines.

## Machine limits
The computer has little free memory. Open one file at a time with a short Python one-off (`/mnt/newvolume/VSCode_Projects/nhai/.venv/bin/python -c ...`, PyMuPDF `pymupdf` for PDFs, `openpyxl` read-only with `data_only=True` for workbooks, `python-pptx` for slides) and close it. Never run the SAMANVAY pipeline, test suites or anything long-running.

## Reply
Counts only: findings judged, TP, FP, UNSURE, and the time taken. Do not quote document content in the reply.
