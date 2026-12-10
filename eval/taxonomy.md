# Finding taxonomy (shared by rule authors and the blind labeller)

Scoring (`eval/score.py`) matches a finding to a key item when **family** and **attribute** are equal and the locations overlap (same document role + page, same structure, or chainage within ±50 m).

- Rule authors: the rule's `family` comes from `rules/ruleset.toml`; the outcome `key` must be `"<attribute>:<identity>"` with `<attribute>` taken from this table.
- Labeller: every key item uses one `family` and one `attribute` from this table.

| Family | Attribute | Discrepancy it covers | Checks |
|---|---|---|---|
| CHAINAGE | project_limits | Start/end chainage or project length differ between documents | C01 |
| CHAINAGE | tcs_coverage | TCS schedule gap, overlap, To−From ≠ length, total ≠ project length | C02 |
| CHAINAGE | schedule_total | A schedule's listed items don't add up to its stated total | C05 |
| CHAINAGE | chainage_format | Malformed chainage, from ≥ to, out of order, outside project limits | C23 |
| STRUCTURE | structure_missing | A structure in one document (Sch B, estimate, P&P, GAD) is absent from another | C03, C30 |
| STRUCTURE | structure_type | Same location, different structure type | C03, C04 |
| STRUCTURE | span_arrangement | Span arrangement / number of spans differs | C04 |
| STRUCTURE | structure_length | Overall length differs | C04 |
| STRUCTURE | structure_width | Deck / carriageway width at a structure differs | C04 |
| STRUCTURE | skew | Skew angle differs | C04 |
| STRUCTURE | duplicate | Same structure or facility listed twice | C24 |
| STRUCTURE | culvert_class | A "culvert" longer than the culvert limit (should be a bridge) | C38 |
| DIMENSION | vertical_clearance | Clearance below the code minimum, or differs between documents | C14 |
| DIMENSION | cross_section_width | Lane / shoulder / median / service-road width below the code or inconsistent | C15 |
| DIMENSION | row_width | Right of way below the code minimum without extra land listed | C17 |
| DIMENSION | pavement_input | Pavement design input (CBR, msa, design period, VDF) outside code limits | C26 |
| CROSS-PARAM | cost | Project cost figures differ (estimate, report, PPT) | C07 |
| CROSS-PARAM | design_speed | Design speed differs between documents | C08 |
| CROSS-PARAM | lanes | Number of lanes / configuration differs | C08 |
| CROSS-PARAM | project_param | Other package-level parameter differs (length, ROW, carriageway width, terrain) | C08 |
| CROSS-PARAM | facility | Facility (bus bay, truck lay-by, toll plaza, rest area) differs between Sch B, Sch C, estimate | C19 |
| CROSS-PARAM | junction | Junction list / type / chainage differs between documents | C20 |
| CROSS-PARAM | traffic | Traffic figures differ (traffic report, main report, PPT) | C36 |
| CROSS-PARAM | pavement_chain | Pavement crust or design traffic differs along the chain report → Sch B/D → TCS → estimate | C25 |
| BOQ | arithmetic | qty × rate ≠ amount, wrong sub-total or abstract roll-up, hard-coded override, broken formula | C06 |
| BOQ | boq_duplicate | Same BOQ item twice, or unit inconsistent | C24 |
| BOQ | quantity | Quantity differs from the TCS widths × lengths re-derivation | C27 |
| GEOMETRY | curve_radius | Horizontal radius below the code minimum for the design speed | C09 |
| GEOMETRY | speed_restricted_curve | Sch D speed-restricted curve list disagrees with the curve report / P&P | C10 |
| GEOMETRY | superelevation | Superelevation above the cap or inconsistent with radius and speed | C11 |
| GEOMETRY | gradient | Gradient above the ruling / limiting value | C12 |
| GEOMETRY | vertical_curve | Vertical curve shorter than the code minimum | C13 |
| GEOMETRY | transition | Transition length differs from the formula | C35 |
| EDITION | code_edition | Superseded or wrong code edition cited | C18 |
| COMPLETENESS | missing_section | A required schedule section or DPR volume is missing | C21, C22 |
| COMPLETENESS | foreign_text | Copy-paste from another project (other NH number, place, date) | C29 |
| COMPLETENESS | revision_mismatch | Documents of different revisions / dates mixed in one package | C40 |
| COVERAGE | unreadable_page | Raster / unreadable page not covered by checks | C41 |
