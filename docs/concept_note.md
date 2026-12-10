# SAMANVAY: does the DPR agree with itself?

**Concept note.** Offline cross-document review of highway DPR packages for NHAI, with measured accuracy.

## 1. The problem, in one real example

On NH-52, Schedule A lists a bridge at km 194.825 with a width of 8.40 m. Schedule B lists the same bridge at 8.45 m. Both schedules were issued together in the public tender documents, and the difference was not corrected before the re-tender. A review officer would have to hold both schedules side by side, bridge by bridge, to see it. SAMANVAY reports it, with both pages cited, with no code written for that package.

A DPR package is fifteen or more documents, often 700+ pages and a cost workbook with tens of thousands of formulas, prepared by different people over months. The most common faults are not in any single document. They are disagreements *between* documents: a structure with one span arrangement in Schedule B and another in the plan and profile; a carriageway width in the cross-section drawings that is not the one in Schedule B; a cost in the presentation that is not the cost in the estimate; a stretch total in Schedule B that does not add up to the project length. Today these are found, if at all, by an officer reading every document against every other one.

On the reference DPR provided for the hackathon (15 files, 774 pages), SAMANVAY raises 161 findings in about two minutes on an ordinary laptop. All 161 (after fixes; 114 of 153 in the first, blind run) were confirmed against the source pages by an independent check (section 4), including structures whose span or width differs between Schedule B, the plan and profile and the estimate, structure counts in the report that do not match Schedule B, cost break-ups and traffic figures that differ between the report, the presentation and the estimate, gradients above the ruling value and estimate cells showing a formula error.

## 2. What SAMANVAY does, and how it differs

NHAI's Technical Schedule Analyzer checks Schedules B and C against norms; Margsarthi answers questions. SAMANVAY checks that the **whole package agrees with itself and with the right edition of the code**: schedules, cross-sections, plan and profile drawings, estimate, curve report, presentation and alignment. It also **measures how often it is right**.

For each finding the officer sees:
- what was compared: document, page or cell, and the value on each side;
- the clause it relies on (code, edition, clause or table, source page) and whether that clause value has been verified;
- an image of the cited place in each document;
- the label "Machine-generated: pending officer review".

The officer accepts, rejects or edits each finding. Accepted findings become an **observation register** (XLSX), an **observation letter** to the consultant (DOCX) and a **one-page committee summary** (PDF). When the consultant resubmits, a re-check shows which observations are resolved, still open or new.

Where SAMANVAY cannot read something reliably (a scanned page, two readings that disagree), it says **NOT VERIFIABLE** and gives the reason. It does not guess.

### One finding, as the officer sees it

From the synthetic demonstration package (public; no real project data):

| | |
|---|---|
| **Observation** | Span arrangement of the minor bridge at Ch. 21+640 differs: Schedule B 1x15, estimate 1x18 |
| **Severity** | Major |
| **Side A** | Schedule B, page 6: 1x15 (image of the table row shown) |
| **Side B** | Cost estimate, sheet "Bridge", cell G6: 1x18 (image of the cell shown) |
| **Basis** | Internal consistency: the same structure must have the same dimensions in every document |
| **Proposed action** | Make the span arrangement of MNB at 21+640 the same in all documents (estimate: 1x18 vs Schedule B: 1x15) |
| **Status** | Machine-generated: pending officer review. The officer accepts, rejects (with a reason) or edits the wording. |

A finding that relies on a code value names it in the same way, for example "IRC:SP:84-2019 cl 2.9.6.2 / Table 2.8, ruling gradient 2.5% [register row R038, VERIFIED]".

### How it runs

```
Upload (PDF, XLSX, PPTX, KMZ, or a ZIP of the package)
  -> worker reads each document into facts with page/cell provenance   (first findings in ~7 s)
  -> rules compare documents by chainage and structure                  (whole package ~2 min)
  -> officer reviews findings with both sides side by side
  -> observation register, letter, committee summary; re-check on resubmission
```

## 3. Method

1. **Read every document into facts with provenance.** Each value (a span, a width, a chainage, a cost line, a gradient) is stored with the page and box, or sheet and cell, it came from. Tables are read with a second reader as a check; values on drawings need two agreeing readings.
2. **Join by chainage and structure.** Schedule A, Schedule B, the plan and profile, the GAD and the estimate are matched structure by structure (chainage within a tolerance, same type), and stretch by stretch.
3. **Apply a rule pack with verified clauses.** 48 rules in 9 families (chainage, structures, dimensions, geometry, cross-document parameters, estimate arithmetic, completeness, code editions, coverage). Every code value comes from a clause register of 496 rows, each with code, edition, clause, source page and status; 468 have been verified against the source page by an AI reading (not yet by an engineer), and 34 of the 41 rows that rules use are also signed off by a second such reading. A rule can raise more than an Advisory only when every row it relies on is verified and signed off. Thresholds are data, not code: NHAI changes a value in the register and the next run uses it.
4. **Officer review.** Nothing leaves the system as an observation without an officer's decision; every decision is kept in a tamper-evident log. An agreement matrix shows each project figure (cost, design speed, traffic, length) in every document that states it, with the one that differs highlighted.

**Where AI is used, and why the checks are deterministic.** AI does the reading: a neural OCR model (RapidOCR, run locally) reads drawing sheets whose text was exported as outlines, and document-intelligence techniques identify each document's role, read tables by their layout and tie drawing labels to the values beside them. The checks themselves are deliberately deterministic: each verdict is a written rule applied to values with a known source, so the same package always gives the same findings, and every finding traces to the page or cell on each side and the clause it relies on, with no black box in between. The brief asks for exactly this: reliability, explainability and evidence links. No language model takes part in any verdict, and SAMANVAY makes no cloud calls.

## 4. Measured results

All figures are **agent-labelled (independent subagent)**, that is, checked by separate AI models, not by an engineer. One built an answer key from the source documents alone, and the key was frozen before the first run was scored; others judged findings against the source pages without seeing the key. In the first column every finding was judged. In the second, only new or changed findings were judged afresh; the rest keep their earlier verdict. Ranges are 95% intervals. The first column is the blind run (before any fix); the second is after fixes informed by error analysis on the same DPR, so it is not blind.

| Measure | Before fixes (blind) | After fixes (not blind) |
|---|---|---|
| Findings confirmed correct (precision) | 114 of 153 = 74.5% (67.1–80.8%) | 161 of 161 = 100% (97.7–100%) |
| Known discrepancies found (recall, blind key) | 27 of 81 = 33.3% (24.0–44.1%) | 55 of 81 = 67.9% (57.1–77.1%) |
| Wrong Critical findings (no Critical is raised on this package) | 0 | 0 |
| Structures: precision / recall | 93.1% / 15 of 30 | 100% / 23 of 30 |
| Geometry: precision / recall | 88.9% / 4 of 4 | 100% / 4 of 4 |
| Estimate arithmetic: precision / recall | 87.0% / 4 of 10 | 100% / 9 of 10 |
| Cross-document figures: precision / recall | 0 of 2 / 1 of 20 | 11 of 11 / 10 of 20 |
| Planted errors caught (99 single-error copies of the source files) | 88 of 99 = 88.9% (81.2–93.7%) | 96 of 99 = 97.0% (91.5–99.0%) |
| Table cells read correctly: in tables SAMANVAY reads / all key cells | 136 of 178 = 76.4% / 136 of 300 = 45.3% | 196 of 229 = 85.6% / 196 of 300 = 65.3% |
| Schedule table cells captured (every parsed cell stored; PDF key cells only) | not measured | 228 of 230 |
| Time to first findings / whole package | 7 s / 2 min | 7 s / 2 min (laptop, one worker; through the deployed site, four runs: 7–8 s / 114–127 s, same 161 findings) |

**Second packages, no package-specific code.** On three public tender packages, SAMANVAY finds the NH-52 bridge-width conflict above, exercises 7 GAD checks on the NH-515 GAD volume (two runs give identical results), and on the NH-744A control raises one chainage finding (a drain-table row whose stated length exceeds To − From by 100 m), which an independent adjudicator confirmed against the page. There, the checks added in the second loop first raised 8 false alarms (rows on opposite sides of the road taken as overlapping, among others); a blind adjudicator found them, and they were fixed for their class before these figures were taken.

**What is weak, and why.** Recall is 55 of 81: half of the cross-document figures (10 of 20) and half of the Schedule B stretch totals and chainage limits (6 of 12) are still missed. Readers that raised false alarms on unusual layouts in independent checks were cut back or withdrawn rather than shipped: report counts, cost break-ups and estimate formulas abstain when unsure, and in the second loop four changes failed independent verification three times: three new readers (the project length across wrapped report lines, crust layers by pavement type, free-text lane descriptions) were withdrawn or narrowed, and the reading of Schedule C headings is kept with the lead's fixes and its risks stated; some correct findings were given up for that, and each is listed in the technical documentation. Precision of 161 of 161 means no finding of the final run is currently judged wrong; one of them (a bridge width) was judged wrong earlier and correct by a later adjudicator. The numbers after fixes were measured on the same package that guided them, so they are not blind; the technical documentation gives the full analysis.

## 5. Technology, security and hosting

- **Standard, open stack:** Python, SQLite, PyMuPDF, openpyxl, FastAPI; a browser interface with nothing to install. Licensed Apache-2.0 (PyMuPDF is AGPL; source is shipped).
- **Offline by design:** the server makes no outbound connections, which is enforced in the code and proven by a test. A self-hosted install needs no internet.
- **Security:** login and per-project access on every route, upload limits and archive checks, document parsing isolated in a worker with memory and time limits, a hash-chained review log, dependencies pinned by hash, a non-root container. Every control has a test (docs/security.md).
- **Hosting:** one Docker Compose file runs the web app, the worker, nightly backups and HTTPS. The hosted demo runs on a server in India; NHAI can run the same file on its own, NIC or MeitY-empanelled servers.
- **Data:** a DPR uploaded for review stays in its login-protected project and can be purged completely.

## 6. How NHAI would use it

- **DPR cell:** run every incoming DPR before the technical review meeting; the officer starts from a ranked list of cited disagreements instead of a blank page, and sends the observation letter from the accepted findings.
- **Consultant self-check:** the same tool, given to consultants, catches the disagreements before submission. That is where most of the time saving is.
- **Resubmission:** the re-check shows which observations the consultant actually resolved.
- **Rule-pack ownership:** NHAI's standards team maintains the clause register and rule settings as data files, with an update channel to field offices; every run records which rule pack it used.
- **Rollout:** pilot on DPRs under review in one regional office; widen the extractors to the main consultants' document layouts from the officers' corrections; connect to NHAI's file tracking and data lake.

## 7. Team and roadmap

**Team:** [team names and roles: filled in by the team before submission].

**Next steps:**
- read the permitted value of every Schedule D deviation reliably, so that a width narrower than the deviation allows is a firm finding;
- widen the cross-document readers (counts, cost break-ups, estimate structure lengths) as more DPR layouts are seen;
- single sign-on, PostgreSQL and signed audit checkpoints for production;
- a rule-pack update channel;
- OCR for scanned drawings once its accuracy on chainages and dimensions is good enough to report;
- optionally, observations drafted in plain language by a cloud or on-premises language model, written only from each finding's own evidence and still marked for officer review; the verdict would stay with the rules.

## 8. Where each assessment criterion is answered

### What the notice asks for, and where SAMANVAY does it

| The notice asks for | What SAMANVAY does |
|---|---|
| (i) Extraction from reports, schedules, tables, drawings, BOQs and estimates | Text, tables and drawing labels are read from PDF, Excel, PowerPoint and KMZ, each value with its page, cell or drawing position; neural OCR for drawing sheets whose text was exported as outlines (scanned pages are listed as not read); every table cell of the schedules is kept with its row |
| (ii) Technical validation of design parameters, including geometry, against IRC and MoRTH | Curve radius, superelevation, transition, gradient, widths and pavement checked against clause values held in a register with verified source pages |
| (iii) Schedule validation against reports, design chapters and drawings: chainages, structures, dimensions | Schedules A to D reconciled with the drawings, estimate, report and presentation by chainage; range tables checked row by row (length, totals, overlaps, order) |
| (iv) Completeness and consistency across reports, schedules, drawings and estimates | Missing volumes and sections, facilities in one document but not another, every mention of a parameter compared, estimate arithmetic and duplicates |
| (v) Structured observations: deficiency, evidence, source reference, requirement | Each finding carries the value read, the clause or document relied on, a severity, a compliance action and a link to the highlighted source |

| Expected characteristic | How it is met |
|---|---|
| Reliability | Precision and recall measured against an answer key, with sample sizes and intervals; mutation tests; abstains rather than guesses when a value cannot be read twice |
| Explainability | Every finding shows the rule in plain words, the values compared and the source page or cell; no black-box step decides a verdict |
| Practical use | Upload a package, review findings with keyboard shortcuts, export the letter and register; runs offline on a laptop or one server |
| Not a general-purpose chatbot | A fixed set of DPR checks driven by a rule catalogue NHAI can edit; every finding is marked "Machine-generated: pending officer review" |


| Criterion | Evidence in this submission |
|---|---|
| Innovation | Cross-document reconciliation (schedules, drawings, estimate, reports, presentation, KMZ); values read from drawings with two-reading agreement and abstention; an edition-aware clause register with verified source pages; measured accuracy on a blind answer key; re-check of resubmissions |
| Feasibility | Runs end to end on the real reference DPR in about 2 minutes on a laptop, offline; precision, recall, mutation and cell-accuracy figures with sample sizes and intervals; honest limitations (technical documentation, section 6) |
| Scalability and sustainability | Same build on three public packages with no package-specific code (the second loop's false alarms found there were fixed for their class, section 4); rules and clause values are data files NHAI edits; standard open-source stack; one Docker Compose file for NHAI's own servers; consultant self-check mode |
| Presentation and documentation | This note; technical documentation with the generated rule catalogue; sample observation register, letter and committee summary (docs/sample_outputs); a 3–5 minute video; a hosted demo with a 60-second path for judges |
