# SAMANVAY UI specification

The web UI is plain HTML, CSS and JavaScript with no build step and no external requests.

- **Tokens:** `samanvay/web/static/tokens.css` is the only file with colour values (`tools/ui_lint.py` enforces it).
- **Components and layouts:** `samanvay/web/static/style.css`.
- **Shell, helpers and every screen except review:** `samanvay/web/static/app.js`. **Review screen:** `review.js`.

## 1. Who it is for

NHAI review officers on office desktops (1366 to 1920 px wide), accountable for each decision and working through
a package for hours. Judges and senior officers are secondary readers. A phone can read and decide one finding
at a time; it is not the main target.

## 2. Principles

1. The decision controls and the sources are on screen together at 1366×768.
2. Officer language only: document titles ("Schedule B", "Cost estimate"), chainage as "km 18+420", words for
   severities and decisions. Internal type codes such as `SCHEDULE_B` never appear.
3. Progress is always visible: "42 of 161 decided".
4. Dense and calm: one accent colour, no gradients, motion only as a response to an action.
5. A single decision can be undone; a bulk action is confirmed first.
6. "Machine-generated: pending officer review" is never reworded or hidden.

## 3. Tokens

- **Colour roles:** `--primary`, `--success`, `--danger`, `--warning`, `--mark` (evidence highlight and the selected
  stretch), the `--sev-*` severity set, neutrals `--bg`, `--surface`, `--surface-alt`, `--border`, `--border-strong`,
  `--text`, `--text-muted`. Every text pair is at least 4.5:1.
- **Type:** system fonts. Sizes 12, 13, 14, 16, 20, 26 px, plus `--fs-value` (18 px) for the values that disagree.
  Tables and list meta use tabular numerals.
- **Spacing:** 4, 8, 12, 16, 24, 32, 48 px. **Radii:** 3, 6, 10 px.
- **Motion:** `--dur-fast` 120 ms, `--dur` 200 ms, `--ease`; switched off under reduced motion.
- **Breakpoints:** compact below 1024 px (list and finding are separate screens, controls 44 px high), wide from 1600 px.

## 4. Shell and navigation

- **Header:** the brand links to Projects; a breadcrumb shows Projects › project › run; then the offline badge and the user.
- **Project navigation** (`.subnav`, on every project screen): Findings, Agreement, Coverage, Re-check, Audit log as
  links with `aria-current`; Upload and Export are buttons on the right.
- **Addresses:** `#/findings/{run}?f={finding}&status=…&sev=…&family=…&q=…&km=…` keeps the selected finding and
  filters across a refresh and can be shared. Other routes: `#/projects`, `#/login`, `#/upload/{project}`,
  `#/matrix/{run}`, `#/coverage/{run}`, `#/recheck/{project}`, `#/audit/{project}`.
- Each route sets the page title and moves focus to the main region.

## 5. Components

| Component | Class or function | Notes |
|---|---|---|
| Page header | `pageHead()` | title, one-line summary, actions |
| Data table | `dataTable()` | one helper for every table; numeric columns right-aligned; scrolls sideways when narrow |
| State box | `stateBox()` | loading, empty (names the next action), error (what happened and what to do) |
| Toast | `toast()` | confirms an action; can carry one action such as Undo |
| Dialog | `dialog()` | native `<dialog>`; reject, modify, bulk accept, export, keyboard help |
| Severity badge | `.sev` | word and colour together |
| Chainage strip | `.strip` | bars of findings per stretch, coloured by the worst severity; click to filter; "No chainage" count |
| Counter | `.counter` | "n of N decided" with a progress bar |
| Finding row | `.finding-row` | a button per finding; checkbox for accepting several together |
| Group row | `.group-row` | a rule with 8 or more findings folds; shows the severity mix and how many are pending |
| Comparison | `.compare`, `.cmp` | the values that disagree, each with its document and place |
| Evidence viewer | `.viewer`, `.evidence` | page extract or spreadsheet cell; side by side; zoom |
| Decision bar | `.decision-bar` | previous, next, Undo decision, Accept, Modify, Reject; always visible |
| Clause card | `.clause` | code, edition, clause, value, source, verified or not |
| Matrix cell | `.mx-*` | each state has a word (Reference, Agrees, Differs, Not verifiable); "Differs" opens the finding |

## 6. Writing

- Plain and exact, in the voice of an experienced colleague. No selling, no apology.
- A button says what happens ("Upload and check", "Record rejection"), and the same word appears in the toast and the audit log.
- An error says what happened and the next step. An empty state names the next action.

## 7. Accessibility

- Keyboard: every control is reachable; a visible focus ring; a skip link; single-key shortcuts can be switched
  off in the keyboard help.
- The findings list is a list of buttons, navigation is links, and no state relies on colour alone.
- No horizontal scrolling of the page at 375 px.

## 8. Checks before finishing UI work

- `python tools/ui_lint.py samanvay/web/static`
- the full test suite (it includes a Chrome walk of the judge's path at laptop and phone size)
- a keyboard walk and screenshots at 1366×768, 1440×900 and 375×812
