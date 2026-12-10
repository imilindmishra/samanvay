# SAMANVAY UI specification (T-49)

One look for the website, the static HTML report and the exports. The tool should feel like a serious government engineering tool: calm, dense, easy to read and fast with the keyboard. Vanilla JS and CSS only. No CDN, no web fonts, no telemetry, no Node toolchain.

- **Tokens:** `samanvay/web/static/tokens.css` is the only file that contains colour literals.
- **Components and layouts:** `samanvay/web/static/style.css`.
- **Static mock of the review screen:** `docs/ui_mock.html`. It uses synthetic placeholder data only.

## 1. Principles
1. The evidence comes first. Every finding shows its source values, the document, page or sheet and the clause, without extra clicks.
2. The officer decides. Every machine finding carries the label **"Machine-generated: pending officer review"** until an officer decides it. Abstentions (NOT VERIFIABLE) are shown with their reason and are never hidden.
3. Colour is never the only signal. Severity, status and clause verification always show text.
4. Every action has a keyboard path, and the focus ring is always visible.
5. The header on every screen shows the badge **"No cloud AI · no outbound calls"**. SAMANVAY makes no cloud calls and uses no cloud AI.

## 2. Tokens (tokens.css)
| Group | Tokens | Notes |
|---|---|---|
| Font | `--font-sans` 'Segoe UI', system-ui, sans-serif; `--font-mono` Consolas, DejaVu Sans Mono | System fonts only |
| Type scale | `--fs-xs` 12, `--fs-sm` 13, `--fs-md` 14 (body), `--fs-lg` 16, `--fs-xl` 20, `--fs-2xl` 26 px; `--lh` 1.5 | Dense tables use 13 px |
| Spacing | `--sp-1..7` = 4, 8, 12, 16, 24, 32, 48 px | 4/8 px grid |
| Shape | `--radius-sm` 3, `--radius` 6, `--radius-lg` 10 px; `--shadow-1`, `--shadow-2` | Shadows are subtle |
| Neutrals | `--bg`, `--surface`, `--surface-alt`, `--border`, `--border-strong`, `--text`, `--text-muted`, `--text-inverse` | `--text-muted` is 6.5:1 on white; input borders are 3.8:1 |
| Accent | `--accent` (deep blue), `--accent-hover`, `--accent-weak`, `--focus` | Only one accent colour |
| Severity | `--sev-critical`, `--sev-major`, `--sev-minor`, `--sev-advisory`, `--sev-nv`, each with `-bg` and `-text` | White text on the solid colour is at least 5.2:1; `-text` on `-bg` is at least 7:1 |
| Status | `--ok`/`--ok-bg` (VERIFIED, accepted), `--warn`/`--warn-bg` (UNVERIFIED), `--error`/`--error-bg` | |
| Evidence | `--hl-fill` (translucent amber), `--hl-stroke` | Highlight boxes on crops |

All text pairs meet WCAG 2.1 AA. The ratios were checked with the WCAG relative-luminance formula when the tokens were written.

## 3. Components (style.css class names)
- **Severity badge** `.sev.sev-{critical|major|minor|advisory|nv}`: an uppercase text label on a solid colour, minimum width 72 px.
- **Machine label** `.machine-label`: a dashed grey chip with the exact text "Machine-generated: pending officer review".
- **Finding row** `.finding-row`: severity badge, title, then a meta line (OBS id · chainage · the documents in conflict · confidence) and a status line (pending / accepted by NAME / rejected: reason / abstained). The selected row uses `aria-selected="true"`, an accent left border and a tinted background. Sort order is severity, then confidence.
- **Filter chips** `.chip[aria-pressed]`: severity (with counts), family, status and document.
- **Clause card** `.clause` (green left border and a VERIFIED tag) or `.clause.unverified` (amber, UNVERIFIED tag). It shows the code, edition, clause/table, value, source URL and page. A finding that relies only on UNVERIFIED clauses is capped at Advisory.
- **Evidence frame** `.evidence` with `.evidence-head` (document role · page/sheet · table/row or cell · sha256 prefix) and `.evidence-body` (a rendered crop or cell card). The highlight `.hl` uses `--hl-fill` with a 2 px `--hl-stroke` outline.
- **Split view** `.split`: two evidence frames side by side for cross-document findings; `.split.single` shows one. The `s` key toggles it, and `[` / `]` cycle through the evidence.
- **Buttons** `.btn`, `.btn-primary`, `.btn-accept`, `.btn-reject`, `.btn-icon`. Icon buttons always have an `aria-label` that includes the shortcut key. Shortcuts are shown with `<kbd>`.
- **Tabs** `.tabs > .tab[role=tab][aria-selected]`.
- **Per-document progress** `.progress` (name, "pages done/total", a 6 px track).
- **States** `.state` (empty, with a one-line hint about what to do next), `.state` + `.spinner` (loading; the spinner stops when reduced motion is set), `.state-error` (plain message and error code, no stack trace).
- **Toast** `.toast[role=status]`: bottom right, disappears after 4 s, confirms decisions ("OBS-0013 accepted · recorded in the audit log").
- **Data table** `table.data`: sticky header and row hover. Used for the project list, coverage, audit and the matrix.
- **Header** `.app-header`: brand, project · NH · km range · run, the `.badge-offline` badge, then user (role) and Sign out.

## 4. Layouts
| Screen | Layout |
|---|---|
| Review, ≥ 1600 px wide (1920×1080) | 3 panes: findings list 30% · source viewer 45% · finding card 25%. Panes scroll on their own; the page itself never scrolls. |
| Review, < 1600 px (1366×768) | 2 panes: findings list 360 px on the left. On the right, the finding card sits on top (max 44% of the height, two inner columns: values + requirement / why + action + buttons) and the source viewer fills the rest. |
| Login | A centred `.panel` 360 px wide: username, password, Sign in. Errors appear inline with no detail about which field was wrong. The rate-limit message reads "Too many attempts, wait a minute". |
| Project list | `table.data`: name, visibility (Public demo / Private), latest run, counts by severity, open. Empty state: "No projects yet". |
| Upload | Drop zone and file picker (.pdf .xlsx .xls .pptx .kmz .kml .zip), then a `.progress` list with one row per document and its pages. The review link becomes active as soon as the first findings exist. |
| Triage (Findings tab) | The review screen above, with the list sorted by severity × confidence and filters for family, status and document. |
| Coverage | `table.data`, one row per document: role, pages, text-layer %, raster pages, tables parsed, rows checked, "not checked" reason. A rules table follows: rule, examined, findings, passes, not verifiable. |
| Consistency matrix (cut, T-53) | Not built: the split view already shows both documents' values for every cross-document finding, and the coverage screen lists what was read. Kept here as a later screen: parameters × documents. Each cell shows the value and a page link; a mismatch cell uses `--sev-major-bg` and the text "≠". |
| Re-check | Previous run and new run selectors, then four lists with counts: still open, resolved, not re-checked (with the missing documents), new. Empty state when the project has only one run. |
| Audit log | `table.data`: time, officer, finding, verdict, reason, hash prefix, and a "Chain verified: ok" line at the top. |
| Judges' landing | Headline at `--fs-2xl`, "Try it in 60 seconds" with 3 numbered steps, one primary button "Open the demo project", the badge, and links to the docs. |

## 5. Accessibility
- The focus ring is 3 px `--focus` with a 2 px offset (`:focus-visible`) on every interactive element. A skip link jumps to the finding card.
- Every icon-only button has an `aria-label`. Lists use `role=listbox/option` with `aria-selected`. Tabs use `role=tab/tablist`. Toasts use `role=status`.
- Keyboard path (review): `/` search · `j`/`k` next/previous finding · `a` accept · `m` modify · `r` reject (reason required) · `s` split view · `[` `]` evidence · `+`/`-` zoom · `e` export · `?` help. Tab order: header → tabs → list → viewer → card actions.
- Every text pair meets 4.5:1; controls and the focus ring meet 3:1. Motion respects `prefers-reduced-motion`.

## 6. Review checklist (used for agent screenshots, T-49 and T-53)
1. No page-level scroll on the review screen at 1366×768 or 1920×1080. Each pane scrolls on its own.
2. 3 panes at 1920, 2 panes at 1366. Nothing is clipped or overlapping, and the card's action buttons are visible without scrolling the page.
3. Every finding shows a severity text badge, and the card shows the machine label.
4. The clause card shows VERIFIED or UNVERIFIED as text.
5. The evidence shows the document, page/sheet and a visible highlight. A cross-document finding shows both sides.
6. The header shows the "No cloud AI · no outbound calls" badge.
7. Only system fonts. No external requests (the CSP is `default-src 'self'`, so no inline styles or inline scripts in the app).
8. No sample content: synthetic or public data only.

## 7. Agent review log
- Round 1 (headless Chrome on 127.0.0.1, 1366×768 and 1920×1080, screenshots in `runs/ui_review/`): checklist items 1–8 pass. One issue was found: titles in the findings list did not line up because the badge width varied by severity. Fix: a fixed 124 px badge column.
- Round 2: titles line up at both sizes. 1920 shows 3 panes and 1366 shows 2 panes (card above the viewer, with the action buttons visible). No page scroll and no external requests.

APPROVED-BY-AGENT

- Round 3 (T-53, in-app browser on 127.0.0.1:8766, 1366×768 and 1920×1080; public-demo projects from the public tender packages and the synthetic package, plus a private project made from the synthetic package through the new upload screen): landing page, login, projects with project creation, upload with per-document progress, review (2 panes at 1366, 3 at 1920), coverage, audit log and re-check. Checklist items 1–8 pass; every request went to 127.0.0.1; the only console error is the expected 401 from /api/me before sign-in. Issues found and fixed: evidence crops were not scaled up to the frame width (now fit the width; zoom still overrides); the login screen kept the previous screen's run label in the header; the projects table reused the card's `.actions` class and its links sat lower than the row (renamed `row-links`); the new-project field was too narrow for its hint; coverage showed "0 pages read" for workbooks and KMZ (now "—"); re-check showed severity as plain text (now the severity badge); action text showed internal keys such as `span_arrangement:MNB@21640` (now "span arrangement of MNB at 21+640", fixed in the rule engine). `tools/ui_lint.py` passes (no colour literals outside tokens.css, every button has text or a label, every data view has an empty state).

SCREENS APPROVED-BY-AGENT

