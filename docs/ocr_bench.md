# OCR benchmark (T-05): GO/NO-GO per candidate

Machine-generated benchmark. Numbers only; per-page detail stays in the private run folder.

**Method.** Self-supervised: pages that already have a text layer are rendered to images, OCR'd, and the numeric tokens of the OCR output are matched (multiset recall, exact string) against the page's own text layer. Seeded page pick (30 report/schedule pages across MAIN_REPORT, PAVEMENT_REPORT, TRAFFIC_REPORT, SCHEDULE_B + 5 PLAN_PROFILE/TCS_DRAWINGS pages). s/page = render + OCR wall time on the reference laptop (4-core i5, 7.5 GiB RAM, no GPU), model load excluded. Peak RAM = max RSS of the OCR child process (resource.getrusage).

**Run settings.** onnxruntime threads = 2 (shared laptop); RapidOCR detection resized to longest side 2000 px, recognition on the full render; child killed above 1536 MB RSS; 300.0 s wall budget per candidate x dpi, pages in seeded random order (a cut run scores the pages it finished; see 'jobs done').

**GO rule.** numeric-token match >= 95.0% at <= 300 dpi AND <= 3.0 s/page AND peak RAM <= 1536.0 MB AND installs from pip wheels (Linux server image + Windows).

## Verdicts

| candidate | verdict | dpi | numeric match % | s/page | peak MB | reason |
|---|---|---|---|---|---|---|
| none | **NO-GO** | - | n/a | n/a | n/a | baseline: no OCR, raster pages reported as NOT READ |
| rapidocr | **NO-GO** | 300 | 79.1 | 11.4 | 804.7 | misses at every dpi; reported dpi: match_pct < limit 95.0; s_per_page > limit 3.0 |
| tesseract | **NO-GO** | - | n/a | n/a | n/a | no tessdata: PyMuPDF built-in Tesseract and the tesserocr wheel ship the engine but no language data; tesseract-ocr/tessdata needs apt (not approved) |

## Detail per dpi

| candidate | dpi | pages | numeric match % (all / reports / drawings) | chainage match % | word recall % | s/page | peak MB | page errors | jobs done | run status |
|---|---|---|---|---|---|---|---|---|---|---|
| rapidocr | 200 | 34 | 73.5 / 90.3 / 33.9 | 63.7 | 91.1 | 8.2 | 792.8 | 0 | 40/41 | budget |
| rapidocr | 300 | 23 | 79.1 / 88.7 / 30.5 | 72.4 | 95.8 | 11.4 | 804.7 | 0 | 27/41 | budget |

## Raster pages (TRAFFIC_REPORT; no text layer, so no accuracy score)

| candidate | dpi | pages | mean OCR confidence | numeric tokens found |
|---|---|---|---|---|
| rapidocr | 200 | 6 | 0.9 | 108 |
| rapidocr | 300 | 4 | 0.9 | 68 |

## Versions

- pymupdf 2.2
- onnxruntime 1.32.0
- python 3.13.7
- rapidocr-onnxruntime 1.2.3
- opencv-python 5.1.0.95
