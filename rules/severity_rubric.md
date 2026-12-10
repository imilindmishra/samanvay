# Severity rubric (v1, 9 Dec 2026)

Severity is set by consequence, not by rule type. The TOML `severity` is the default; a rule may raise or lower it per finding; the engine then applies the caps below. Every finding stays "Machine-generated: pending officer review" until an officer decides.

| Severity | Meaning (consequence) | Examples |
|---|---|---|
| Critical | Affects approval or safety: scope, cost or a safety-relevant code minimum is wrong | structure in Schedule B missing from the estimate; radius below absolute minimum and not in Schedule D; clearance below the code minimum; TPC changes by more than the threshold |
| Major | Must be corrected before approval but does not change scope/safety on its own | dimension or chainage mismatch between documents; radius below desirable minimum; parameter disagreement across documents |
| Minor | Correction needed, low consequence | schedule sums off by a small amount; chainage notation; misclassified culvert; duplicate entry |
| Advisory | For officer attention; the tool cannot assert a deficiency | revision tags; unread pages; quantity re-derivation; any check relying on a clause not VERIFIED and signed off |

Caps enforced by the engine (`samanvay/rules/engine.py`):
1. Any relied-on register row not VERIFIED, or not signed off (`signed_off_by` empty, T-37) → at most **Advisory**; the card shows the clause status.
2. **Critical** never rests on drawing-only evidence (a single drawing token or GAD/P&P/TCS-drawing facts alone) → **Major**.
3. A deviation listed in Schedule D turns a compliance FINDING into PASS with the deviation as evidence.
4. Missing inputs give NOT_VERIFIABLE with a reason, never a guess.
