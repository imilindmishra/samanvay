# Re-judging brief (consistency pass)

Follow `eval/adjudicator_brief.md` in full (what you may open, what you must not open, verdict meanings, machine limits, reply format), with these differences:

- **Worksheet:** `private/labels/rejudge_worksheet.jsonl`. **Output:** append to `private/labels/rejudge.jsonl`.
- You must also not open `private/labels/adjudication*.jsonl` or any earlier verdicts.
- **Judge identical situations identically.** Before writing a verdict, check whether you already judged a finding with the same rule and the same kind of situation; if so, give the same verdict unless the documents differ, and say how they differ.
- **Rounding:** a printed value that differs from the value computed from other printed values by no more than half a unit of its last printed digit is rounding, not a discrepancy (FP). A larger difference is a discrepancy even when small.
- **Deviations and restrictions:** when Schedule D (or the schedule's own notes) approves a deviation or a lower design speed covering the location and element, judge the finding against the relaxed requirement. If the deviation is generic ("as per TCS / Schedule B"), it covers the element only when the cited TCS or Schedule B entry itself shows the value.
- **Clause applicability:** a cited clause value that does not apply to the element or location (wrong lane class, terrain, road category) makes the finding FP.
