# Synthetic DPR fixtures (T-04)

```bash
cd $ROOT && $PY tests/fixtures/make_synth.py --out tests/fixtures/synth_v1 --clean-out tests/fixtures/synth_clean --seed 7
cd $ROOT && $PY -m unittest tests.test_synth -v
```

An **invented** four-lane HAM project, laid out like a real NHAI schedule package so extractors and rules
can be debugged without the hackathon sample. Every name and value is made up; every page says
"SYNTHETIC TEST DOCUMENT". Output is byte-identical per seed (`MANIFEST.sha256` lists every binary).

- `synth_v1/`: 44 planted defects in 12 families, listed in `planted.json`.
- `synth_clean/`: the same package with no defects (`planted.json == []`). Rules should give **0 Major/Critical** here.
- `*/truth.json`: what each document literally says. This is the extractor ground truth.

## Project

"Four-Laning of Demopur - Testnagar Section of NH-999X (Design Ch. 10+000 to Design Ch. 40+000) on Hybrid
Annuity Mode in the State of Exampleland". Length 30.000 km, plain/rolling, design speed 100 km/h, 4-lane divided:
carriageway 2 x 7.0 m (lane 3.5 m), paved shoulder 2.5 m, earthen shoulder 1.5 m, raised median 5.0 m, ROW 60 m,
flexible pavement for 50 msa / 20 years, effective subgrade CBR 8 %, GST 18 %. Existing chainage = design chainage.
Every document is at revision R2 and dated 01-12-2026.

## Files (names are neutral; detect the role from content)

| File | Role | Content cues |
|---|---|---|
| 01_schedule_A.pdf | SCHEDULE_A | "SCHEDULE - A", Annex-I stretches, existing junctions, existing structures; Annex-II ROW table |
| 02_schedule_B.pdf | SCHEDULE_B | "SCHEDULE - B", service roads (2.8), VUP/LVUP/SVUP/PUP tables (2.9.x), TCS table (2.10), junctions (3.1), pavement (5), box culverts (7.2, **continues across pages 5-6 with a repeated header**), pipe culverts (7.3), major and minor bridges (7.4, 7.5) |
| 03_schedule_C.pdf | SCHEDULE_C | bus bays, truck lay-bye, toll plaza, lighting |
| 04_schedule_D.pdf | SCHEDULE_D | design parameters, codes table, deviations (Annex-I), Table D1 speed-restricted stretches |
| 05_tcs_schedule.pdf | TCS_SCHEDULE | A4 landscape; Sr / From / To / Length / TCS No. / Description, plus a summary |
| 06_tcs_drawings.pdf | TCS_DRAWINGS | A3; index sheet + one sheet per TCS-1..4; element labels with widths in m, "PROW 60.000 m", crust notes |
| 07_plan_profile.pdf | PLAN_PROFILE | A3; 6 sheets of 5 km; chainage ticks; curve boxes ("HIP CH.", "R =", "Lc =", "Ls1 =", "Design Speed (V) =", "e(%) ="); callouts "TYPE: / CHAINAGE: / SPAN:" plus a structure-detail strip in the profile band (B.C / 13+050 / 2X3.0 M, same values: the second token); profile with "G=..%", "PVI CH." |
| 08_gad_structures.pdf | GAD | A3; one "GENERAL ARRANGEMENT DRAWING OF <TYPE> AT CH. x" sheet per bridge/underpass; two tokens per value (dimension chain in mm and NOTES in m; title block and the "CL OF .. CH." elevation label) |
| 09_main_report.pdf | MAIN_REPORT | limits, design standards, traffic (AADT), pavement, structure counts, cost (Rs. Cr.), codes |
| 10_pavement_report.pdf | PAVEMENT_REPORT | msa, LDF 0.75, VDF, CBR tests, design CBR, crust |
| 11_cost_estimate.xlsx | COST_ESTIMATE | RECAP + bill sheets with qty x rate formulas **and cached values**; `Mes-MCW` is hidden |
| 12_curve_report.xlsx | CURVE_REPORT | `HCR` (strings like `12+600.00m`, `800.000m`), hidden `HCR Data` (one uncached formula column H), `VCR` and hidden `VCR DATA` (grades as fractions) |
| 13_alignment.kmz | ALIGNMENT_KMZ | `doc.kml`: chainage points every 1 km; placemark "Proposed Centreline" made of LineStrings of 6 vertices (20 m spacing), every 7th reversed, one 20 m gap near Ch. 25+000; plus a "PROW Boundary LHS" line placemark. Geometry is tangents + circular arcs using the curve-report radii (no spirals) |

## Values a reader should extract (clean twin; v1 differences are listed in planted.json)

Structures in Sch B (width 24.5 m for all; vertical clearance only for underpasses):

| Type | Ch. | Spans | Skew | VC (m) |
|---|---|---|---|---|
| MJB | 14+250 | 3 x 30.0 | 0 | - |
| MNB | 12+180 / 21+640 / 33+410 | 2 x 10.0 / 1 x 15.0 / 3 x 8.0 | 10 / 0 / 15 | - |
| VUP | 16+520 / 27+900 | 1 x 20.0 | 0 / 5 | 5.5 |
| LVUP | 19+060 / 36+240 | 1 x 12.0 | 0 | 4.0 |
| SVUP | 24+380 | 1 x 7.0 | 0 | 4.0 |
| PUP | 30+820 | 1 x 7.0 | 0 | 3.0 |
| Box culverts | 11+300 (1x3.0), 13+050 (2x3.0), 18+400 (1x2.0), 22+700 (1x4.0), 26+150 (1x3.0), 29+650 (1x2.0), 31+950 (2x2.0), 35+500 (1x3.0), 37+150 (1x2.0), 39+200 (1x2.0) | | | |
| Pipe culverts (dia 1.2 m) | 15+600 (1), 20+900 (1), 23+900 (2), 28+300 (1), 34+600 (1), 38+400 (2) | | | |

Other values:
- Junctions: 11+850, 17+300, 23+500, 28+640, 34+900. Bus bays: 12+900 LHS and 25+300 RHS. Truck lay-bye: 31+400. Toll plaza: 30+200.
- TCS schedule: 26 contiguous rows from 10+000 to 40+000 (TCS-1 19,700 m, TCS-2 6,100 m, TCS-3 1,700 m, TCS-4 2,500 m). Service and slip roads total 8,400 m (both sides).
- Curves: 13 horizontal curves. Radius is 360 m to 2,000 m with e no more than 5 % when R > 400 m. One curve is speed-restricted: Ch. 31+100 to 31+420, R 360 m, 80 km/h, e 7 %. It is listed in Sch D Table D1 and in the deviations. PVIs every 2 km. Grades up to 1.5 %. K is 150 (crest) or 75 (sag).
- Estimate (clean): civil cost Rs 2,904,066,000, TPC Rs 3,426,797,880 (`RECAP!C16`), project length `RECAP!C3` = 30.
- Main report: TPC Rs 342.68 Cr, design speed 100 km/h.

`truth.json` has the full detail, with the page of every row and the cell of every estimate figure.

## Planted defects (synth_v1)

| Family | IDs (expected rule) |
|---|---|
| CHAINAGE | D01 limits in main report (C01); D02 gap, D03 overlap, D04 length arithmetic in TCS schedule (C02); D05 service-road total (C05); D06 From > To (C23) |
| STRUCTURE | D07 culvert missing from estimate, D08 extra bridge in estimate, D09 PUP missing on P&P, D15 report count (C03); D10 span, D11 width (estimate), D12 span (P&P) (C04); D13 duplicate in Sch B (C24); D14 culvert of 7 m classed as culvert (C38) |
| DIMENSION | D16 VUP clearance 5.0 m, D17 LVUP span 10.5 m (C14) |
| COMPLIANCE | D18 ROW 45 m (C17); D19 TCS-2 paved shoulder 1.5 m (C15); D38 design CBR 18 % (C26) |
| GAD | D20 span, D21 width, D22 clearance vs Sch B (C04); D23 Sch B structure without GAD, D24 GAD without Sch B structure (C03) |
| GEOMETRY | D25 R 230 m (C09); D26 Table D1 speed vs curve report (C10); D27 e 8 % (C11); D28 grade 3.6 % (C12) |
| BOQ | D29 hard-coded amount, D30 #REF!, D31 SUM range misses a row (C06); D32 duplicate item (C24) |
| CROSS-PARAM | D33 design speed (C08); D34 TPC (C07); D35 bus bays (C19); D36 junctions (C20); D37 msa (C25) |
| EDITION | D39 IRC:SP:84-2014, D40 IRC:SP:73-2018 (C18) |
| COMPLETENESS | D41 foreign NH number (C29); D42 TCS drawings at R0 (C40) |
| COVERAGE | D43 raster-only page (C41) |
| KMZ | D44 centreline 400 m short (C33) |

Each `planted.json` entry has `id, family, doc, role, expected_rule, description`, a location
(`page` and/or `sheet`+`cell`, plus a short `text`) and `may_also_trigger` (rules that may also fire
legitimately, e.g. D13 duplicate → C03).

Not generated: traffic report, PATSC PPT and road-furniture drawings. Add them when a rule needs them.
