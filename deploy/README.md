# Deploying SAMANVAY

One Docker image runs both the web app and the worker. `deploy/compose.yaml` starts four containers:

| Service | What it does |
|---|---|
| `caddy` | HTTPS on ports 80/443 (automatic certificates), gzip, `noindex`, upload size limit 1.5 GB (10 MB on every other request) |
| `web` | the website and API (`python -m samanvay serve`), not reachable from outside except through Caddy; health check on `/health` |
| `worker` | runs uploaded packages one at a time in a child process capped at 3 GB of memory and 20 minutes |
| `backup` | nightly copy of the database plus run metadata into the `backups` volume; keeps the last 7 |

Data lives in Docker volumes: `data` (database, uploads, runs, evidence images), `backups`, and Caddy's certificates.
SAMANVAY makes no cloud calls and uses no cloud AI: the only network traffic is the website itself and Caddy's certificate renewal.

## Requirements
- Linux server with Docker Engine and the Compose plugin; 4 vCPU / 16 GB recommended (2 vCPU / 8 GB works; uploads take longer).
- A domain name pointing at the server, ports 80 and 443 open.
- About 5 GB of disk plus the size of the packages you upload.

## Install
```bash
tar -xzf samanvay-src.tgz && cd samanvay
export DOMAIN=dpr.example.in
docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml exec -T web python -m samanvay user add admin --role admin   # prints a random password
python3 tools/smoke.py --base https://dpr.example.in --expect 'ok==1'
```
On first start the `web` service creates a read-only public demo project from the bundled synthetic package (`seed-demo`); public tender packages can be added as further demo projects (see 'Demo projects'). Accounts: `python -m samanvay user add NAME --role admin|officer|viewer` inside the `web` container. Viewers (e.g. evaluation committees) can read and practise decisions without touching the official review log.

Every `docker compose -f deploy/compose.yaml ...` command (also `exec`, `cp`, `logs`, `ps`) needs `DOMAIN` set: run `export DOMAIN=dpr.example.in` once per shell.

For a local test on one machine: `DOMAIN=localhost docker compose -f deploy/compose.yaml up -d --build`, then `python3 tools/smoke.py --base https://localhost --insecure --expect 'ok==1'` (Caddy issues a local certificate).

To give Caddy a contact address for certificate notices, add a global block `{ email ops@example.in }` at the top of `deploy/Caddyfile`.

## Where it can run
- **NHAI's own server** or a **NIC / MeitY-empanelled cloud** VM: the same commands. No outbound internet is needed after the image is built, except Caddy's certificate renewal (or use the organisation's own certificate with a `tls cert.pem key.pem` line in the Caddyfile).
- Behind an existing reverse proxy: remove the `caddy` service, publish `web` on 127.0.0.1:8000 and set `FORWARDED_ALLOW_IPS` to the proxy's address.

## Operations
| Task | Command (from the `samanvay` folder) |
|---|---|
| Status | `docker compose -f deploy/compose.yaml ps` |
| Logs | `docker compose -f deploy/compose.yaml logs --tail 100 web worker` |
| Update | `tar -xzf samanvay-src.tgz` over the folder, then `docker compose -f deploy/compose.yaml up -d --build` |
| Backup now | `docker compose -f deploy/compose.yaml exec backup /app/deploy/backup.sh` |
| Restore | stop `web` and `worker`, copy a `samanvay-*.db` from the `backups` volume over `/data/samanvay.db`, start again |
| Verify the review log | `docker compose -f deploy/compose.yaml exec web python -m samanvay verify-audit` |
| Delete a project's data | `docker compose -f deploy/compose.yaml exec web python -m samanvay purge --project PROJECT_ID` |

## Demo projects
Open demo projects (visibility `public-demo`: anyone can read them without signing in, nobody can change them) are
created by `tools/seed_demo.py`, which runs each package through the normal pipeline and pre-renders every evidence
image, so browsing is equally fast on a small machine:

| Project id | Package |
|---|---|
| `demo` | synthetic package bundled in the image (always seeded by the `web` service) |
| `nh52`, `nh515`, `nh744a` | public tender packages NH-52, NH-515 Pkg-3 (incl. the D-4 GAD volume), NH-744A |

The public packages are not in the source bundle (they are not ours to redistribute; download them from the URLs in
`public_pkgs/MANIFEST.csv`). Put them into the data volume as `/data/public_pkgs/{NH52,NH515,NH744A}/`; the `worker`
service seeds every missing project from there at start-up (`--if-empty`), or run it by hand:
```bash
docker compose -f deploy/compose.yaml cp public_pkgs web:/data/public_pkgs
docker compose -f deploy/compose.yaml exec -T worker python tools/seed_demo.py --pkgs /data/public_pkgs --if-empty --expect 'projects>=4' --expect 'prerendered_pct==100'
```
It prints `projects= findings= prerendered_pct=` (and `ttff_s`/`total_s` per project). After any later run of a
login-only project, pre-render its evidence the same way: `python tools/seed_demo.py --prerender-only --project ID`.

## Judge accounts
Evaluation committees get `viewer` accounts: they can read the open demo and the login-only project `NHAI sample`
(id `nhai-sample`), and practise accept / modify / reject. Viewers' decisions go to a separate sandbox table, never
to the official review log, and the `backup` service clears that table every 24 hours
(`python tools/judge_accounts.py --reset-sandbox`).

```bash
# 1. on the laptop: three viewers with random passwords, written only to this file (mode 600, never into source)
python tools/judge_accounts.py --new private/judge_credentials.txt
# 2. on the server: create the viewers and the 'NHAI sample' project, passwords read from stdin
docker compose -f deploy/compose.yaml exec -T web python tools/judge_accounts.py --apply - < judge_credentials.txt
```
Re-running step 2 resets the same accounts to the passwords in the file. To disable an account:
`docker compose -f deploy/compose.yaml exec -T web python -c "from samanvay.web import auth; c=auth.connect(); c.execute(\"UPDATE app_user SET disabled=1 WHERE name='judge1'\"); c.commit()"`.

## Hosted plan (GCP trial)
The team's hosted instance for the hackathon (Q-29). **These steps are done by a person; the build agents never run them.** Exact commands are in `HUMAN_TODO.md`.

- **Region and machine:** asia-south1 (Mumbai); e2-standard-4 (4 vCPU, 16 GB), 30 GB balanced disk, static external IP, firewall 80/443 open, SSH only from the team's IP addresses; budget alerts at $150 and $250.
- **Machine-size timeline:** e2-standard-4 from setup until **1 Feb 2027** (unless results are out earlier), then e2-standard-2 (2 vCPU, 8 GB). Evidence images are pre-rendered, so judges' browsing is equally fast on either size; only new uploads take longer.
- **Resize runbook** (at night IST; 1–2 minutes down; the static IP and disk stay):
  ```bash
  gcloud compute instances stop samanvay-vm --zone=asia-south1-a
  gcloud compute instances set-machine-type samanvay-vm --zone=asia-south1-a --machine-type=e2-standard-2
  gcloud compute instances start samanvay-vm --zone=asia-south1-a
  ```
  Docker restarts the stack on boot (`restart: unless-stopped`); then run `tools/smoke.py` against the site.
- **Trial end:** the free trial ends 90 days after sign-up. If results come later, upgrade the billing account to paid before that date (Console → Billing → Upgrade), or the VM is stopped.
- **After results (Q-30):** delete the hackathon sample from the server: `python -m samanvay purge --project <sample project id>` inside the `web` container, then delete the backups that contain it (`docker volume rm samanvay_backups` after stopping the stack, or delete the individual files), and finally the VM and disk if the site is no longer needed.
