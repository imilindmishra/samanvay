# SAMANVAY security: threat model, controls, residual risks

For engineers and IT officers who host SAMANVAY or review it before use. It covers the product: the web app, the
worker, the Docker deployment and the data they hold. Each control names the automated test that proves it
(`python -m unittest tests.<module>` from the `samanvay/` folder). Tests use synthetic data only.

**SAMANVAY makes no cloud calls and uses no cloud AI.** Every check runs on the server it is installed on.

## 1. What we protect

| Asset | Where it lives |
|---|---|
| Uploaded DPR documents (PDF, XLSX, PPTX, KMZ) | `data/uploads/<project>/`, then `data/runs/<run>/input/` |
| Findings, extracted values, evidence crops | SQLite file `data/samanvay.db`, `data/runs/<run>/evidence/` |
| Officer review decisions (the audit log) | `review` table, hash-chained and append-only |
| Accounts and sessions | `app_user`, `app_session` (passwords as scrypt hashes; only a sha256 of each session id is stored) |
| The hackathon sample (Q-30) | one login-only project on our own server |

## 2. Threat model

### 2.1 Untrusted uploads
Anyone with an account on a project can upload files. A file may be built to harm the server: a malformed or
huge PDF or workbook that exploits or stalls a parser, a zip bomb, a zip whose paths escape the upload folder
(zip-slip), symbolic links, or simply a very large body that fills the disk.

Controls:
- Extension allow-list (.pdf .xlsx .xls .pptx .kmz .kml .zip); hidden files and other types are refused.
- Size limits: Caddy caps upload bodies at 1.5 GB and every other request at 10 MB; the app refuses a declared
  body over 1.5 GB before reading it, counts the bytes of bodies sent without a length (chunked) as they arrive
  and stops at the same limit, and caps each file at 1 GB (plan & profile volumes can exceed 300 MB).
- Zips: every entry is checked before anything is written; absolute paths, `..`, drive letters, backslash
  tricks and symlinks are refused; uncompressed total ≤ 3 GB; compression ratio ≤ 100; nested zips are not opened;
  each entry is copied with a cap at its declared size.
- Parsing never runs in the web process. The worker runs each job in a child process with its own process group,
  a memory limit (RLIMIT_AS, 3 GB by default) and a 20-minute wall-clock cap; a crash or kill marks the job
  failed and the web stays up. Inside a job, table extraction has a per-page time cap.

### 2.2 Abuse of accounts and sessions
Password guessing, stolen or forged sessions, cross-site request forgery (CSRF), clickjacking.

Controls:
- Login limit: 5 wrong passwords per minute per client address, counted before the password is checked, so
  parallel guesses cannot slip past. Unknown user and wrong password get the same answer and take the same time.
- Passwords: scrypt (16 MB per hash), minimum 10 characters. Accounts are created only by an administrator
  (`python -m samanvay user add`); there is no self sign-up.
- Sessions: random 256-bit id in an HttpOnly, Secure, SameSite=Strict cookie; 12-hour expiry; logout deletes it.
- CSRF: every POST/DELETE under `/api/` except login needs the session's own `X-CSRF-Token`; login accepts JSON
  only, which a cross-site form cannot send.
- Browser hardening on every response: Content-Security-Policy (`default-src 'self'`, no inline script,
  `frame-ancestors 'none'`), X-Frame-Options DENY, X-Content-Type-Options nosniff, Referrer-Policy no-referrer,
  X-Robots-Tag noindex, `Cache-Control: no-store` on the API, HSTS behind HTTPS, no `Server` header.
  Errors never carry stack traces or file paths.

### 2.3 Cross-project leakage
An officer of one project must not read or change another project: findings, evidence images, exports, run
comparisons, jobs, uploads or data deletion, whether by guessing ids (IDOR) or by path tricks.

Controls:
- Every route that touches project data looks up the project from the object itself (finding → run → project,
  job → project) and checks membership. A non-member gets 404, the same as a missing object, so ids cannot be
  probed. Anonymous users get 401 everywhere except `/health`, login, static files and the public demo.
- Public-demo projects are read-only for everyone; judges' viewer accounts write practice decisions to a separate
  sandbox table, never to the real audit log.
- Bulk review checks every finding before the first write. Comparing two runs of different projects is refused.
- Evidence ids and numbers are integers; image files are served only from the run's own evidence folder, even if
  a manifest were altered; static files cannot leave the static folder.
- Deleting a project's data needs the project owner or an administrator.

### 2.4 Handling the hackathon sample (Q-30)
The notice says the sample "shall not be shared, published or used for any other purpose".
- It sits only on our own VM in an Indian region (GCP asia-south1, Mumbai), in a private project visible only to
  judge accounts. Judge credentials travel only inside the submission zip.
- The site sends `X-Robots-Tag: noindex, nofollow` (app and Caddy), so search engines do not list it.
- The human uploads it through the UI; it is never in a public demo, screenshot, repository or the source zip
  (`tools/hygiene_check.py` blocks sample-derived files).
- After results: `python -m samanvay purge --project <id>` (or DELETE `/api/projects/<id>/data`) removes uploads,
  runs, crops and pipeline rows, then compacts the database so the text does not linger in free pages. Then delete
  the backups taken while the sample was present
  (`docker compose -f deploy/compose.yaml exec backup sh -c 'rm -f /backups/*'`), or wait 7 days for them to rotate out.

### 2.5 No outbound calls
An in-process guard (`samanvay/netguard.py`) is installed by the web and worker processes at start. Any connection
to a non-loopback address raises an error; host names are refused without a DNS lookup. `/health` reports
`outbound_guard: 1`.

### 2.6 Audit-chain limits
Each review row stores the hash of the row before it; database triggers block UPDATE and DELETE. This detects an
edited, re-hashed or deleted row (`python -m samanvay verify-audit`). It does **not** stop someone with full write
access to the database file (a server administrator) from rebuilding the whole chain, and it cannot detect the
newest rows being cut off. Roadmap: signed checkpoints, i.e. periodically sign the head hash with a key held
outside the server and print it in every exported register, so a rebuilt chain no longer matches.

## 3. Controls and the tests that prove them

| Control | Test |
|---|---|
| Route inventory: every route is listed and checked; a new route fails the test until it is | `test_security.SecurityTest.test_route_inventory` |
| Anonymous refused on every route except /health, login, static, public-demo reads | `test_security.SecurityTest.test_anonymous_refused_on_every_route`, `test_public_demo_readable_never_writable_anonymously` |
| Cross-project IDOR on findings, finding card, evidence, exports, runs, diff, jobs, upload, delete | `test_security.SecurityTest.test_cross_project_idor_every_route`, `test_cross_project_mixed_ids`; `test_web.WebTest.test_non_member_gets_404` |
| Path traversal in evidence ids and numbers, exports, static files, altered manifests | `test_security.SecurityTest.test_path_traversal` |
| CSRF on every unsafe route (missing, wrong and another session's token) | `test_security.SecurityTest.test_csrf_on_every_unsafe_route`, `test_login_rejects_cross_site_form_posts` |
| Oversize upload (declared and chunked) refused before the body is stored | `test_security.SecurityTest.test_oversize_upload_refused_before_reading`, `test_caddy_limits_request_bodies`; `test_upload_jobs.UploadJobsTest.test_zip_bomb_and_oversize_rejected` |
| Zip-slip, symlinks, nested zips, expanded-size cap, zip bomb ratio | `test_security.SecurityTest.test_zip_slip_variants`; `test_upload_jobs.UploadJobsTest.test_zip_slip_rejected`, `test_zip_bomb_and_oversize_rejected` |
| Per-page parser cap on a crafted page with 10,000 vector paths | `test_security.SecurityTest.test_parser_time_cap_on_heavy_page`; `test_tables` |
| Worker memory and time caps; a crashed job never takes the web down | `test_upload_jobs.UploadJobsTest.test_worker_crash_marks_job_failed`, `test_worker_timeout_marks_job_failed` |
| Login limit, including parallel guesses and username spraying | `test_security.LoginLimitTest`; `test_web.RateLimitTest.test_wrong_password_rate_limited` |
| Cookie flags | `test_web.WebTest.test_login_cookie_flags` |
| Security headers on every kind of response; no Server header; HSTS behind HTTPS; no stack traces | `test_security.HeadersTest` |
| Outbound-call guard | `test_web.WebTest.test_outbound_connect_raises` |
| Audit chain detects edits, re-hashing and deletion | `test_audit` |
| Purge leaves no text in the database files | `test_security.PurgeTest` |
| Every dependency pinned by version and sha256 | `test_security.DependencyPinTest` |

## 4. Weaknesses found and fixed in T-55

1. **Login limit could be beaten with parallel requests.** Attempts were counted only after the (slow) password
   check, so 12 simultaneous guesses were all checked. Now each attempt is counted first and refunded on success.
2. **Chunked uploads skipped the size check.** A body sent without a length was spooled to disk in full before any
   limit applied (on a server without Caddy in front). Bytes are now counted as they arrive.
3. **A slow second-opinion table parser could crash extraction.** Its timeout escaped `extract_tables`, failing
   the document instead of skipping the page.
4. **Purge left deleted text in the database file.** SQLite keeps deleted rows in free pages until it compacts;
   purge now compacts the file and truncates the write-ahead log.
5. Hardening: evidence images are served only by file name inside the run's evidence folder, even if a manifest
   on disk were altered.

6. **Deleted findings' ids could be reused (found by the two-jobs system test, plan item 9).** "Delete project data"
   keeps the append-only review rows, which still name the deleted finding ids. SQLite reused those ids for the
   next run, so an old officer decision could appear on an unrelated new finding, and re-running rules on that run
   failed with a foreign-key error. Run and finding ids are now never reused (`AUTOINCREMENT`); a regression check
   is in `tests/test_upload_jobs.py`. Databases created before this change keep the old behaviour: create a fresh
   database at deployment.

## 5. Dependencies

Known-vulnerability scan (development-only tool, not in the image), Wed 9 Dec 2026:
`pip-audit -r requirements.txt --no-deps --disable-pip` reported "No known vulnerabilities found". It sends the
package names and versions to the public PyPI/OSV vulnerability database.

`requirements.txt` pins every runtime package, including transitive ones, by exact version and sha256 hash of
the Linux x86_64 wheels for CPython 3.12 (the Docker image) and 3.13. With hashes present pip refuses any file
whose hash differs. The Dockerfile installs wheels only (`--only-binary=:all:`), so no package build scripts run,
and with `--no-deps`, so nothing outside the list is pulled in (OCR uses opencv-python-headless in place of the
opencv-python that rapidocr-onnxruntime declares).
Versions and licences are listed in `NOTICE` (PyMuPDF is AGPL-3.0; see NOTICE and QUESTIONS.md Q-21).
The base images are pinned by digest (`deploy/Dockerfile`, `deploy/compose.yaml`).

To update: change the version, then download the wheels without installing and hash them:
`pip download --only-binary=:all: --python-version 3.12 --platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 -d wheels <pins>`,
`pip hash wheels/*`, edit `requirements.txt`, rebuild the image and run the test suite.

## 6. Operator checklist

- Publish only Caddy's ports 80/443; the app port stays inside the Docker network (`FORWARDED_ALLOW_IPS` trusts
  only the proxy that can reach it). Limit SSH to known addresses.
- Create accounts with `python -m samanvay user add NAME --role officer|viewer|admin`; give judges viewer accounts.
- Keep the nightly backup volume on the same VM or another Indian-region disk you control.
- Run `python -m samanvay verify-audit` before exporting a final register.

## 7. Residual risks

- **Parser bugs.** PyMuPDF, pdfplumber/pdfminer and openpyxl parse hostile files. A parser memory bug could in
  principle run code inside the worker child. Limits: non-root user in the container, separate child process,
  memory and time caps, no outbound network. Keep dependencies updated.
- **Per-page cap precision.** The default per-page cap uses a timer signal, which fires only between library calls:
  one long call inside PyMuPDF can overrun it (about 1.2 s against a 0.1 s cap on the 10,000-path test page). The
  stricter forked cap (`hard_cap=True`) bounds a page exactly but adds about 20–35% to extraction time, so it is
  not the default for schedule tables. The worker's 20-minute job cap and memory limit always apply, so a hostile
  page can hold the worker for at most one job's time; it cannot take the site down.
- **One worker.** Jobs run one at a time; a member who uploads heavy files repeatedly can delay other jobs.
- **Login limit is per process and per client address.** Many addresses can still guess slowly; long random
  passwords and few accounts are the main defence. Restarting the web process resets the counters.
- **The outbound guard is in-process.** It stops our code and its libraries; it is not a firewall. For defence in
  depth, add an egress firewall rule on the VM (allow only replies on 80/443).
- **Purge keeps review decisions.** The append-only review log keeps officers' decisions and reasons after a
  purge (the audit trail). Officers should not paste document text into reasons on the sample project.
- **Administrators.** Anyone with root on the VM can read all data and rebuild the audit chain (section 2.6).
- **Hashes cover Linux x86_64 only.** Installing from `requirements.txt` on another platform needs its own hashes.
