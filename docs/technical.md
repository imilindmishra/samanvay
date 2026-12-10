# SAMANVAY: technical documentation

SAMANVAY reads a highway DPR package (Schedules A–D, cost estimate, plan and profile, TCS schedule and drawings, reports, presentation, KMZ alignment). It joins what each document says about the same chainage, structure or parameter, and checks the package against itself and against the IRC/MoRTH clauses in a verified clause register. Every finding cites the page or cell on both sides and the clause it relies on, and is labelled **"Machine-generated: pending officer review"**. The officer accepts, rejects or edits each one; the decision is kept in a tamper-evident log, and the accepted findings become an observation register, an observation letter and a one-page committee summary.

**Where AI is used, and why the checks are deterministic.** AI does the reading. A neural OCR model (RapidOCR with its bundled ONNX models, run locally) reads drawing sheets whose CAD text was exported as outlines. Document-intelligence techniques identify each document's role, read tables by their layout (with a second reader on disputed pages) and tie drawing labels to the values beside them by position. The checks are deliberately deterministic: the verdict on every check is computed by a written rule from values with a recorded source, so the same package always gives the same findings, and every finding traces to the page, table, drawing or cell on each side and to the clause it relies on, with no black box in between. The hackathon brief puts reliability, explainability and evidence links first, and this design delivers them. No language model is involved in any verdict, and SAMANVAY makes no cloud calls.

## 1. Architecture and data model

```
Browser (officer, judge)
   │ HTTPS
Caddy (TLS, upload size limits, security headers)
   │
Web app (FastAPI): login, projects, findings, review, exports ──► jobs table
                                                                    │
Worker (separate process, memory and time limits) ──► Checking run (same code as the command line)
    ingest → role detection → extractors → SQLite (facts with page/cell provenance)
                                         → rule engine (rules/ruleset.toml + rules/clause_register.csv)
                                         → findings + evidence → review → exports
```

- **Ingest.** Each file is hashed (sha256), its pages are classified (text, mixed, raster, vector drawing without text) and its role is detected from its title (Schedule A, Schedule B, cost estimate, plan and profile …). A schedules PDF that holds several schedules is split by its "Schedule A/B/C/D" headings.
- **Extract.** One extractor per document type turns tables, drawing text and workbook cells into **facts**: `entity` (structure, curve, carriageway stretch, cost line …), a key (chainage in metres or a structure id), `attribute`, `value`, `unit`, and a link to the exact page and box, or sheet and cell, it came from. On drawings a value is used only when two separate labels on the sheet agree; where they disagree, the fact is marked not verifiable instead of guessed.
- **Check.** Each rule is a small Python function plus a TOML block with its family, severity, tolerances and the register rows it uses. A rule returns, for every item it looks at, **FINDING**, **PASS** or **NOT VERIFIABLE** (with the reason). A rule that relies on a register row which is not VERIFIED and signed off can only raise Advisory findings.
- **Store.** SQLite tables: `document` → `page` → `extract` → `fact`; `run` → `finding` → `evidence` (fact ids on side A and side B); `review` (officer decisions, hash-chained, append-only; edits are refused by database triggers); `job`; users and sessions.
- **Re-check.** When the consultant resubmits, a new run is compared with the previous one: each earlier finding is reported as still open, resolved, not re-checked (the document or rule did not run) or new.
- **Speed.** Files are processed in parallel worker processes, smallest first; single-document checks run as soon as their file is read, so the first findings appear in about 7 s on the reference package; the whole 15-file, 774-page package takes about 2 minutes on a 4-core laptop with one worker.

## 2. Extraction by document type

| Document | What is read | How |
|---|---|---|
| Schedule A (site) | existing structures, utilities, junctions, ROW | table reader with a second-opinion reader on disputed pages |
| Schedule B (development) | carriageway configuration by stretch, structures to be built (type, span, width, length), facilities | table reader; stretch totals checked against the stated project length |
| Schedules C, D | project facilities, deviations from the specification | table reader |
| Cost estimate (XLSX) | formulas and cached values of every sheet; abstract, recap, BOQ lines, TPC | two passes (formulas, cached values), so a hard-coded number among formulas and a cached `#REF!` are both visible |
| Plan and profile | chainage scale, structure call-outs, curve and gradient tables, span labels | page words with positions; values anchored to the nearest verified structure |
| TCS schedule and drawings | typical cross-section types, their stretches and their widths | table reader; drawing labels (two labels must agree) |
| Main report, curve, pavement, traffic reports | stated project length, design speed, lanes, costs, traffic, pavement layers, structure counts | page text with section headings |
| Presentation (PPTX) | cost, length and key parameters as presented to the committee | slide XML |
| KMZ alignment | centreline geometry and its length | KML coordinates, small digitising gaps bridged |

Raster pages (scans) are not read. They are listed by the coverage check (C41) so the officer knows which pages were not covered. An OCR benchmark (docs/ocr_bench.md) found no OCR option accurate enough for chainages and dimensions, so scanned pages are not OCR'd. OCR is used only on drawing sheets whose CAD text was exported as outlines: to find the title of such a drawing volume, and to read GAD sheets (as in the public NH-515 GAD volume), where a value still needs two agreeing labels.

**Cell accuracy.** The independent AI labeller (see section 5) transcribed 300 cells, exactly as printed, from the reference package (tables in the schedules, the TCS schedule and the cost workbook). In the blind run SAMANVAY stored the same value at the same place for 136 of 178 (76.4%, 95% CI 69.7–82.0%) of the cells that sit in tables it read, and 136 of 300 (45.3%, 95% CI 39.8–51.0%) counting every cell. The final build reads more tables (range tables such as safety barriers, among others): 196 of 229 (85.6%) in tables it reads and 196 of 300 (65.3%) overall (section 5); the cells still not read are mostly cost-sheet detail rows and tables no extractor reads yet.

## 3. Validation logic

The full rule catalogue, generated from `rules/ruleset.toml` and `rules/clause_register.csv`, is in `docs/rule_catalogue.md`: 48 rules, all implemented, in 9 families, citing 41 register rows (all VERIFIED, 34 of them also signed off). Families:

- **CHAINAGE:** project limits and every stated project length agree across documents; stretches run forward, without gaps or overlaps, inside the limits; in any From / To / Length table of Schedules B–D, each row's length equals To − From and the rows add up to the stated Total; KMZ length against the stated limits.
- **STRUCTURE:** each bridge, culvert, underpass and flyover is matched across Schedule A, Schedule B, the plan and profile, the GAD and the estimate by chainage (±tolerance) and type; span arrangement, width, length, skew and type are compared; structures present in one list and missing from another are reported; counts in the main report are compared with the schedules.
- **DIMENSION:** lane, shoulder, median, service-road and ROW widths against the IRC:SP:84 minimums; underpass and overpass clearances; pavement design inputs (CBR, design period, lane distribution factor) against IRC:37 and MoRTH limits. A Schedule D deviation that covers the item is not a finding.
- **GEOMETRY:** curve radius, superelevation and gradient against the design speed (IRC:SP:84 tables); vertical curve length (IRC:SP:23); transition length; curves inside the Schedule D speed-restricted stretches.
- **CROSS-PARAM:** cost, design speed, lanes, widths, pavement and traffic figures agree across schedules, reports, estimate and presentation. Every mention counts: each one is compared with the first document that states the figure, with the same qualifier where one is given (minimum or restricted speed; HAM or EPC cost), so a single wrong mention is reported even when another mention agrees. The review screen's Agreement tab shows these as a matrix, one row per parameter and one column per document, with the differing cell linked to its evidence. Facilities and junctions agree between Schedules B and C, the plan and profile and the estimate.
- **BOQ:** quantity × rate = amount; abstract lines equal the sheet totals they quote; recap adds up to the civil cost and the TPC; duplicate rows; numbers typed where the neighbouring cells hold a formula; cells showing a formula error such as #REF!.
- **COMPLETENESS:** Schedules A–D are all present and Schedules B and C carry the IRC:SP:84 Appendix 2 items; the DPR volume list; text copied from another project; mixed revisions.
- **EDITION:** a superseded code edition cited in the DPR.
- **COVERAGE:** pages that could not be read.

## 4. The clause register

`rules/clause_register.csv` holds 496 rows (468 VERIFIED, 28 UNVERIFIED). Each row gives code, edition, clause or table, parameter, value, unit, where it applies, source URL and page, status and sign-off. Values were read from openly available copies of the IRC publications and MoRTH circulars (archive.org, law.resource.org, morth.gov.in). A row is VERIFIED when its value was read from the source page, and signed off when a second reading of that page confirmed value, unit and applicability. A rule uses a row at full severity only when the row is VERIFIED and signed off. Thresholds are never written in rule code: a rule names the register row, and changing the row changes the result on the next run.

Conflicts found in circulating material and how the register settles them (from the open IRC:SP:84-2019 text):

| Parameter | Other figure in circulation | Register value (row, source) |
|---|---|---|
| Minimum radius, plain and rolling terrain | 360 m | 400 m desirable, 250 m absolute only where Schedule B allows (R025, R026; SP:84 Table 2.6) |
| Ruling / limiting gradient, plain and rolling | 3.3% / 5.0% (IRC:73) | 2.5% / 3.3% (R038, R039; SP:84 Table 2.8 governs for 4-lane NH) |
| Light vehicular underpass, vertical clearance | 3.5 m | 4.0 m (R044; SP:84 cl 2.10.2) |
| Safe stopping sight distance, 100 km/h | 182 m | 180 m (R029; SP:84 Table 2.7) |
| Right of way, 4-lane | 45 m | 60 m (R005; SP:84 cl 2.3) |

## 5. Accuracy and performance

**How the numbers were produced.** The reference package is the single real DPR provided for the hackathon. A separate AI assistant (an independent "subagent") labelled a blind answer key from the source files alone, without seeing SAMANVAY's code or output; the key was frozen and its hash checked before the first scored run (`eval/freeze_key.py`). That run was then judged finding by finding against the source pages by other separate AI assistants that never saw the answer key. All metrics below are **agent-labelled (independent subagent)**, that is, checked by separate AI models, not by an engineer; an optional 20-item human check is listed in the hand-over notes.

- **Precision** = findings judged correct ÷ findings judged (unsure excluded).
- **Recall** = discrepancies in the blind key that SAMANVAY reported (same family and attribute, same page, workbook area, structure or chainage ±50 m) ÷ discrepancies in the key.
- **Abstention** = checks that could not be run because a value was missing or unreadable (NOT VERIFIABLE) ÷ all checks run.
- **F1** = one overall score combining precision and recall: 2 × precision × recall ÷ (precision + recall).
- **False-Critical** = Critical findings that were judged wrong.
- Ranges are 95% confidence intervals (Wilson method).

**Blind baseline.** The first final run, scored before any fix below was made: 153 findings (96 Major, 45 Minor, 12 Advisory, no Critical), 3,043 passes and 105 NOT VERIFIABLE outcomes. All 153 findings were adjudicated; none was marked unsure. This run stays frozen and is the only blind measurement on this package.

| | Precision | Recall | F1 | False-Critical | Abstention |
|---|---|---|---|---|---|
| **Blind baseline** | 114/153 = 74.5% (95% CI 67.1–80.8%) | 27/81 = 33.3% (95% CI 24.0–44.1%) | 46.1% | 0 | 105/3301 = 3.2% (95% CI 2.6–3.8%) |

Cells: 136 of 178 (76.4%) in tables SAMANVAY reads; 136 of 300 (45.3%) overall.

**Error analysis of the baseline.** All 39 findings judged wrong traced to a named defect: approved Schedule D deviations not read before flagging widths (9); typed inputs and lump-sum provisions taken for broken formulas (6); revision numbers compared across documents that keep their own counters (5); cover sheets listed as unread (4); connecting highways taken for text copied from another project (3); gradients a few thousandths of a percent over the limit from rounding of levels (3); and 9 others (curve radii inside a speed-restricted stretch, existing vs design length, a canal syphon among pipe culverts, facility names, a pavement design life for a different pavement type). Of the 54 misses, 32 were values never read, 10 were values read but a check that passed when *any one* mention agreed, and 12 had no check at all.

**After the fixes.** Each fix was written for the class of defect, proven first on the synthetic package (one planted case caught, one control passing), then run on the public packages; no rule names a page, sheet, cell or value of the reference package, and a gate checks this on every run. The main changes: every mention of a cost, design speed, traffic figure or project length must agree with the earlier documents, not just one of them; Schedule D deviations are read before a width is flagged; generic range tables (From, To, Length) are checked row by row and against their stated totals; blank superelevation cells pass when the register's formula shows none is needed. New and changed findings were judged by a fresh adjudicator who saw neither the code nor the earlier verdicts; the rest keep their earlier verdict by rule and location. **These numbers are not blind: the fixes were informed by the error analysis of this same key.**

| Family | Precision | Recall | F1 | False-Critical | Abstention |
|---|---|---|---|---|---|
| BOQ | 48/48 = 100.0% (95% CI 92.6–100.0%) | 9/10 = 90.0% (95% CI 59.6–98.2%) | 94.7% | 0 | 1/57 = 1.8% (95% CI 0.3–9.3%) |
| CHAINAGE | 13/13 = 100.0% (95% CI 77.2–100.0%) | 6/12 = 50.0% (95% CI 25.4–74.6%) | 66.7% | 0 | 0/1866 = 0.0% (95% CI 0.0–0.2%) |
| COMPLETENESS | 3/3 = 100.0% (95% CI 43.9–100.0%) | 1/3 = 33.3% (95% CI 6.1–79.2%) | 50.0% | 0 | 1/36 = 2.8% (95% CI 0.5–14.2%) |
| COVERAGE | 2/2 = 100.0% (95% CI 34.2–100.0%) | n/a (n=0) | n/a | 0 | 0/3 = 0.0% (95% CI 0.0–56.1%) |
| CROSS-PARAM | 11/11 = 100.0% (95% CI 74.1–100.0%) | 10/20 = 50.0% (95% CI 29.9–70.1%) | 66.7% | 0 | 8/162 = 4.9% (95% CI 2.5–9.4%) |
| DIMENSION | 1/1 = 100.0% (95% CI 20.7–100.0%) | 1/1 = 100.0% (95% CI 20.7–100.0%) | 100.0% | 0 | 19/230 = 8.3% (95% CI 5.4–12.5%) |
| EDITION | 1/1 = 100.0% (95% CI 20.7–100.0%) | 1/1 = 100.0% (95% CI 20.7–100.0%) | 100.0% | 0 | 3/20 = 15.0% (95% CI 5.2–36.0%) |
| GEOMETRY | 41/41 = 100.0% (95% CI 91.4–100.0%) | 4/4 = 100.0% (95% CI 51.0–100.0%) | 100.0% | 0 | 1/676 = 0.1% (95% CI 0.0–0.8%) |
| STRUCTURE | 41/41 = 100.0% (95% CI 91.4–100.0%) | 23/30 = 76.7% (95% CI 59.1–88.2%) | 86.8% | 0 | 4/1331 = 0.3% (95% CI 0.1–0.8%) |
| **All, final build** | 161/161 = 100.0% (95% CI 97.7–100.0%) | 55/81 = 67.9% (95% CI 57.1–77.1%) | 80.9% | 0 | 37/4381 = 0.8% (95% CI 0.6–1.2%) |

Labels: agent-labelled (independent subagent); after fixes informed by error analysis on the same DPR. Precision from adjudication; recall on blind key items; matching ±50 m. Every finding of the final run carries a verdict: verdicts are carried over by rule and outcome key from earlier adjudications, and every finding new since the last scored run was judged by a fresh adjudicator who saw neither the code nor earlier verdicts. 100% precision here means no finding of this run is currently judged wrong by those adjudicators; it does not mean the tool cannot be wrong, and on other packages it will be. Cells: 196 of 229 (85.6%) in tables SAMANVAY reads; 196 of 300 (65.3%) overall (the first figure's denominator grew from 178 because more tables are now read). Separately, every cell of every schedule table SAMANVAY parses is stored with its page, row and column: 228 of the 230 key cells that sit in PDF schedule tables are among the stored cells ("cells captured"; workbook cells are not part of this figure). This is a different measure from "cells read into named values" and is reported beside it, not instead of it.

Scored runs after the blind baseline: an intermediate one (118/125 = 94.4% precision, 29/81 recall), the end of the first finishing loop (139/145 = 95.9%, 45/81), the first round of the second loop (161/165 = 97.6%, 56/81) and the final one above. No Critical finding is raised on this package, so "0 wrong Critical" proves little here; no Major finding is currently judged wrong either.

**First finishing loop.** It added cross-document reading (structure counts in the report and presentation, the cost break-up by component, CVPD traffic figures, estimate structure sheets, formula checks on measurement and recap sheets). Each reader was checked by independent verifiers with their own synthetic probes; where a reader still raised false alarms after three rounds it was cut back to what could be read safely (section 6), and correct findings were lost in the process: four "the report states different counts on different pages" findings, a presentation PUP count, two underpass widths, one recap label check and four measurement-sheet sum checks.

**Second finishing loop.** Schedule B tables with From, To and Length columns of any kind (barriers, walls, guard rails, pavement stretches) became checkable rows: each row's length against To − From, each stated total against its own column, overlapping stretches of one kind on one side, and rows out of order within a run of rows of the same type. Vertically merged table cells are filled down to the data rows they span (header rows are never filled), which removed a wrong "truck lay-by missing" finding. A typed constant in the estimate is compared with the cell its neighbouring formulas imply, near-duplicate estimate items are flagged (RapidFuzz string similarity, no model), a drawing volume the documents say is attached but is absent is reported once, Schedule C headings are read so its facilities check no longer abstains (this change did not pass independent verification after three rounds; it is kept with the lead's fixes, and its known risks are listed in section 6), TCS sheet variants (TCS-21A, TCS-21B) keep their letter, and a new check compares the existing-road lane description with Schedule A's own carriageway table. Of the six findings judged wrong at the end of the first loop, five are no longer raised because their cause was fixed (two estimate constants that equal their source, the lay-by, a connecting highway now explained elsewhere, a pavement-report cover page); the sixth, a bridge width of 22 m in the estimate against 22.2 m in Schedule B, was judged correct by a fresh adjudicator (the estimate stores exactly 22 and uses it in its slab area), against the earlier verdict; the later verdict is counted. Four findings of the second loop's own first round were judged wrong and fixed at their cause (three out-of-order flags on rows that start a new group, one bypass length checked against existing instead of design chainages).

Correct findings and key items lost in the second loop, listed in full: K-0033 (slip-road rows out of order) was matched only by an order flag the blind adjudicator judged wrong, and the order check no longer raises it; K-0024 was matched only by an existing-chainage structure finding judged unsure, whose change was withdrawn after a verifier showed it could raise false Majors on realigned stretches; one "GAD volume missing" finding is now reported by the new "volume referred to but not submitted" check instead (same volume, once). Four changes did not pass independent verification after three rounds. One, reading Schedule C headings (above), is kept with the lead's fixes; three were withdrawn or narrowed rather than shipped with known false alarms: reading the project length across wrapped report lines (would have caught K-0052; withdrawn), crust layers by pavement type with a pavement-stretch check (would have caught K-0062 and K-0035; withdrawn), and the lane-text reader (kept, narrowed to a fixed list of wordings, and it does not judge a single width given for a divided road).

The misses are now concentrated in cross-document figures (10 of 20 not caught), Schedule B stretch totals and chainage limits (6 of 12) and structure attributes (7 of 30).

**Mutation test.** Copies of the source files were altered one planted error at a time ("mutants") and SAMANVAY was re-run on each. On the original 99 mutants of 10 kinds (shifted chainages, changed spans, widths, quantities, amounts, duplicated BOQ rows, deleted structures, radii, design speed, KMZ end point) the build of the blind run caught 88 (88.9%, 95% CI 81.2–93.7%); 9 of its 11 misses were a design speed changed in one of three report mentions, because the check passed when any mention agreed. The final build (re-measured on the final build of the second finishing loop, 36 minutes, peak memory 0.9 GB) catches 96 of 99 (97.0%, 95% CI 91.5–99.0%), including all 9 design-speed changes. The 3 misses are narrowed widths of an element for which Schedule D lists a deviation for that cross-section type: the deviation's own permitted value could not be read reliably from its wording (section 6), so the element is taken as covered. Five mutants (each a deleted Schedule B row) raise 11 extra findings elsewhere: the Schedule B summary count, the stretch totals and the report's structure counts no longer agree with the shortened list, which is a correct consequence of the planted error. Three new kinds test the new checks (one cost mention changed, a range-table row length changed, a range-table Total changed): 8 of 8 caught. Every changed cross-section row length also shows up as a stretch-total mismatch against the project length, a correct consequence of the planted error. The planted errors are on the same reference package that guided the fixes.

**Generalisation.** The same build, with no package-specific code, was run on three public tender packages (docs/generalisation.md):

| Package | Documents | Findings | Notes |
|---|---:|---:|---|
| NH-515 Package 3 (NHIDCL) | 5 | 36 | 7 GAD checks exercised on the public GAD volume (8 outlined pages OCR'd per volume; two runs identical) |
| NH-52 schedules | 1 | 19 | finds the real Schedule A vs B bridge-width conflict (8.40 vs 8.45 m) at km 194.825 |
| NH-744A schedules (control) | 1 | 8 | 1 chainage finding: a drain-table row whose stated length is 100 m more than To − From, judged a real discrepancy by an independent adjudicator |

The copy-paste false alarm on NH-744A reported after the first loop (the parent highway NH-44 taken as the project highway) is no longer raised. The second loop's new checks were also run on these packages and their 11 new findings were judged by a blind adjudicator against the pages: 3 correct (a Schedule B cross-section row on NH-52 whose From chainage is a typo, raised as both out of order and backwards; a GAD volume that NH-744A says is attached but is not in the package) and 8 wrong. The 8 wrong ones had three causes, each fixed for its class and covered by a synthetic test that fails without the fix: a side column headed "LHS/RHS/Both" was not read as the side, so rows on opposite sides were reported as overlapping (6); a drainage list grouped left side then right side was judged as one sequence (1); "as per GAD drawings attached:" introducing a list stated Nil, here on the next page, was taken as a reference to a volume (1). After the fixes the 8 are gone, the 3 remain, and the reference DPR gives the same 161 findings. Public packages were therefore used to find defects in the second loop; their numbers after the fixes are not blind either.

**Performance** (reference laptop, 4 cores, 7.5 GB RAM, one worker): command-line run of the final build: first findings in 7.5 s, whole package 128 s, 0 crashed rules (the blind run took 7.2 s and 120 s). Through the deployed site (Docker on the same laptop, the 693 MB package uploaded as an officer, three runs, the worker restarted before each): first findings in 7.3 s, 6.8 s and 7.1 s; job done in 114 s, 116 s and 119 s; worker memory peak 1.84, 1.77 and 1.81 GiB (1.63 GiB before the second loop) under its 3.5 GiB container limit and 3 GB job cap, no out-of-memory kill; each run gave the same 161 findings as the command-line run, all labelled for officer review. The image is 710 MB (698 MB before the second loop; the difference is the string-similarity library). These three runs used the build before the last three fixes (section 5, public packages); one further run of the final build gave first findings in 7.9 s, job done in 127 s, worker peak 1.83 GiB and the same 161 findings.

**Tests.** 531 automated tests, all passing on the final build (175 s, also from a clean unzip of the source): extractors and rules on synthetic packages, access control and protection against forged requests on every web address, upload limits, the job queue (two uploads queued while the site keeps answering, run by a separate worker process), exports, the check that no sample data leaks into any package, the planted-error harness, and a browser walk-through of the judge's path (open demo, agreement matrix, coverage, sign in, accept a finding, export) in Chrome at desktop and phone size, and bad input (password-protected, damaged, old-format and scan-only files, nested archives: a plain reason, no crash, no half-made run). Statement coverage of the `samanvay` package is 89% (coverage.py); the least covered parts are the developer probe commands. One timing test is sensitive to machine load: in an earlier full run it failed once (a capped parse took 4.0 s against a 3 s bound); it passed alone and in the final full run. Dependencies: `pip-audit` of the installed environment (10 Dec 2026, after the string-similarity library was added) found no known vulnerability in any runtime or development package; its 12 advisories are all against the virtual environment's own `pip` 25.2, an install tool not used at run time (upgrade it, and check the container image's `pip`, before deployment).

## 6. Limitations

- **One real DPR.** Accuracy is measured on the single real package provided, plus three public packages and a synthetic package. Other consultants' layouts will need extractor work.
- **Raster pages.** Scanned pages are not read; they are listed as not covered. OCR did not reach usable accuracy on chainages and dimensions (docs/ocr_bench.md) and is not used on them; it is used only for drawing titles and GAD sheets with outlined CAD text.
- **Unverified clauses.** 28 of the 496 register rows are not yet VERIFIED; no rule cites them. 7 of the 41 rows cited by rules are VERIFIED but not yet signed off; a rule that relies on such a row can raise only Advisory findings until the row is signed off. Sign-off so far is a second AI reading of the source page, not an engineer's.
- **Road-furniture drawings** are read for coverage only; no rule checks them.
- **GAD checks** are demonstrated on the public NH-515 GAD volume; the reference package contains no GAD volume.
- **KMZ.** The alignment length is checked against the project limits; small digitising gaps are bridged, larger gaps split the centreline and only the longest continuous part is used.
- **Recall gaps** (section 5): half of the cross-document figures and of the Schedule B stretch totals and chainage limits are still not caught (recall 55 of 81 after fixes).
- **Did not pass verification.** Four changes did not pass independent verification after three rounds. Reading Schedule C headings is kept with the lead's fixes (its risks: next item); three were withdrawn or narrowed: the project length stated across wrapped report lines is not read (a sentence is matched one line at a time); Schedule B crust-layer tables are not compared by pavement type, and pavement-type stretches are not compared with the TCS schedule; the existing-lane check judges only a fixed list of wordings and never a single width given for a divided road. The existing-chainage rows of the structure list are not compared with the plan and profile (they use another chainage system).
- **Schedule C facilities.** A facility is counted as provided elsewhere when an estimate line or a sentence in another document names it; a report that only quotes the standard ("rest areas shall be provided ...") counts too. A drawing volume "enclosed as an annex" to Schedule A is reported missing even if its pages sit inside the Schedule A file.
- **Range tables.** Rows out of order are checked only within runs of rows of the same type (or the whole table when most runs are short); widths are checked for plausibility only for carriageway, lane, shoulder, service-road and footpath columns.
- **Cross-document readers are deliberately conservative.** The readers of report and presentation structure counts, the cost break-up and estimate formulas did not pass independent verification on free-form layouts after three rounds; they were cut back to abstain whenever unsure. A page that states two different counts of one structure type is not checked; counts for a part or location of the project, existing-road counts and earlier proposals are skipped; cost per km is not read; a cost figure is read only when its unit (crore, lakh or rupees) is stated; a recap label is not checked when a part code is used twice; a short sum is reported as Minor when the sheet uses references that cannot be followed (INDIRECT, OFFSET, INDEX).
- **Estimate structure sheets:** overall length is not read from the estimate (columns headed "length" there are often piles, walls or barrels), and width only from a single column headed as the overall, deck or out-to-out width.
- **Hidden slide text.** Text that is not shown on a slide (a hidden shape, text at least 90% under a picture, text drawn in its own fill colour) is never used as project data; it is still searched for highway numbers of other projects, and such a finding says the text is not shown. Hidden slides are not read at all. A semi-transparent picture counts as covering. Telling text drawn in its own fill colour from visible text did not pass independent verification on every colour-scheme layout; when the colours cannot be resolved the text is treated as visible.
- **Schedule D deviations.** A width below the value a deviation permits is raised only as an Advisory finding that asks the officer to check the value, and only when the deviation text states the value unambiguously; otherwise the listed deviation is taken to cover the element. Reading deviation values from their wording did not pass independent verification.
- **GAD OCR page budget.** Outlined drawing sheets are read by OCR up to 8 pages per volume, in page order, never by a clock, so two runs give identical results (NH-515 run twice: identical findings and facts). Pages beyond the budget, or left unread because OCR is unavailable, are listed, and a "GAD missing" check then says it cannot verify instead of reporting a missing drawing.
- **Scope cut taken:** OCR of raster pages was dropped after the benchmark; raster pages stay listed as NOT READ.
- **Labels are agent-made.** The answer key and the adjudication were done by independent subagents, not by highway engineers.

## 7. Security and data handling

Summary of docs/security.md:

- Login for everything except a read-only public demo; passwords stored as scrypt hashes; session cookies Secure, HttpOnly, SameSite; CSRF token on every change; login attempts limited per client address, including parallel guesses.
- Every route is listed in a test and checked for anonymous access, access to another project's data, path traversal and CSRF.
- Uploads: size limits at the proxy and in the app (including chunked uploads), zip-slip, symlink and zip-bomb checks; PDF parsing runs only in the worker, under memory and time limits, so a hostile file cannot take the web app down.
- The server makes no outbound connections: an in-process guard refuses them and a test proves it.
- Every dependency is pinned by version and sha256 hash; the container runs as a non-root user without a compiler.
- Officer decisions are hash-chained; editing, re-hashing or deleting a row is detected by `python -m samanvay verify-audit`.
- Purging a project removes its files and compacts the database so no deleted text remains; officer decisions stay in the review log.
- Sample documents are never part of the public demo, the source package or any public output.

## 8. Path to production and further development

- **Single sign-on** (NHAI directory) in place of local accounts; roles for reviewer, approver and consultant.
- **PostgreSQL** in place of SQLite for many concurrent projects; the schema is plain SQL.
- **Signed audit checkpoints**: periodic signatures of the review hash chain, so the log can be verified by a third party.
- **Rule-pack update channel**: NHAI publishes signed updates of `ruleset.toml` and the clause register; each run records the rule-pack hash it used.
- **More DPR layouts**: extractor profiles per consultant format, built from the officer's corrections.
- **Integration**: export to NHAI's file-tracking system; consultant self-check before submission.
- **Feedback loop**: rejected findings, with the officer's reason, feed the next rule-pack release.
- **Drafted observations (optional)**: a cloud or on-premises language model could turn each finding into a plain-language observation, writing only from that finding's evidence and still marked for officer review. It would not decide anything: the verdict stays with the rules, and the current templated wording remains the fallback.

## 9. Running it

Local (Python 3.12+):

```
pip install -r requirements.txt
python -m samanvay run <package folder> --db data/samanvay.db
python -m samanvay user add <name> --role admin
python -m samanvay serve --db data/samanvay.db
```

Self-hosted (Docker; see deploy/README.md):

```
DOMAIN=dpr.example.in docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml exec web python -m samanvay user add <name> --role admin
python tools/smoke.py --base https://dpr.example.in --expect 'ok==1'
```

**Adding a rule.** Write a function in a module under `samanvay/rules/` that takes the run context and yields FINDING / PASS / NOT VERIFIABLE outcomes with their evidence facts; add a `[[rule]]` block to `rules/ruleset.toml` (id, family, title, `fn` = module:function, severity, tolerances, the register rows it uses as `{clause = "Rnnn"}`); add a test on the synthetic package. The rule catalogue regenerates with `python tools/rule_catalogue.py`.
