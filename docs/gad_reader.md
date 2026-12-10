# GAD reader (T-51) — NH-515 package 4, volume D-4

`python -m samanvay.extract.gad --pdf public_pkgs/NH515/D-4.pdf --summary`, OCR on (RapidOCR, 150 dpi, 3x3 tiles).

| | count | % of GAD sheets | two-token agreed |
|---|---:|---:|---:|
| pages | 29 | | |
| GAD sheets | 29 | 100 | |
| pages needing OCR (outlined CAD text) | 21 | | |
| type | 29 | 100 | 16 |
| chainage | 22 | 75.86 | 10 |
| span (arrangement or span length) | 22 | 75.86 | 10 |
| vertical clearance | 5 | 17.24 | 0 |
| overall length / width / skew | 0 | 0 | 0 |
| facts written | 243 | | |

Run: 514 s, maxrss 378 MB, 0 OCR timeouts, 0 page errors. Seven sheets have no chainage because they are
typical drawings (box culverts, typical minor bridge), so they get key_struct = None.

Entity: `structure` (same as Sch B), key_struct `<TYPE>@<chainage_m>`, source_role GAD.

Why some values are not read on D-4:
- Length, width and skew are printed as bare dimensions without a label. The reader does not guess which dimension
  is the length or the width.
- Spans come from the title arrangement `(1x56.0)`, from a support chain (A1 P1 .. A2 plus a dimension between each
  pair), from `45.5+47.5+44.8m SPAN`, from `<mm> c/c OF EXP. JOINT`, or from `(27.0m SPAN)`. The last two give
  span_m with no n_spans.
- OCR fixes: a digit glued to `Km.` or `Ch.` is split off, and `O`/`Q` between digits is read as `0`.
