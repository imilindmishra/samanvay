# Performance on the development laptop (T-54)

Numbers only. `ttff_s` = seconds from the start of a run to the first findings; `total_s` = seconds to the end of
the run (all rules), both from the pipeline's own timings (`timings.json`, the same values `GET /api/jobs/<id>`
returns for an upload). VM numbers: `docs/performance_vm.md`.

**Machine:** Intel Core i5-1135G7 (4 cores / 8 threads, 2.4 GHz base), 7.6 GB RAM (shared with a desktop session,
about 1 GB free at the start), Linux, Python 3.13. One pipeline worker (`SAMANVAY_WORKERS=1`), OCR (RapidOCR)
installed. Measured 9 Dec 2026 with `tools/seed_demo.py` (one run per package, nothing else running).

| Package | Documents | Findings | ttff_s | total_s |
|---|---:|---:|---:|---:|
| synth_v1 (synthetic) | 15 | 51 | 0.57 | 6.28 |
| NH-52 schedules (public) | 1 | 18 | 25.38 | 25.48 |
| NH-515 Pkg-3 incl. GADs (public) | 5 | 45 | 17.80 | 128.21 |
| NH-744A schedules (public) | 1 | 11 | 21.05 | 21.15 |
| Reference package, final scoring run (T-40) | - | - | 7.21 | 120.11 |

Seeding all four demo projects (pipeline + copy of the input + pre-rendering every evidence image) took 3 min 53 s
wall clock; the largest process peaked at 0.65 GB resident memory.

Targets (PLAN.md): first findings ≤ 15 s and the whole package ≤ 180 s. The reference package and synth_v1 meet
both; every package meets the 180 s total. NH-515's first findings come at 17.8 s, when its schedule PDF (read
first, as the smallest file) is done. NH-52 and NH-744A are single schedule PDFs: their first findings appear only
when that one document is done, so ttff_s ≈ total_s. On the e2-standard-4 VM these are re-measured
(`docs/performance_vm.md`).
