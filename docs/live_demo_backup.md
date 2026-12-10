# Live demo backup

If the website is unreachable during judging, everything needed to see SAMANVAY work is in the submission zip:

1. **The video** (portal cut) — the full walkthrough, recorded on the live site.
2. **`report.html`** — the static, self-contained report of the demo run: open it in any browser, offline. Every finding with its evidence crops, clause and status.
3. **The source** — run it locally on any machine with Docker:
   ```bash
   DOMAIN=localhost docker compose -f deploy/compose.yaml up -d --build
   ```
   then open https://localhost (self-signed certificate on localhost), sign in with the demo viewer account printed by `python -m samanvay user list`, and open the demo project.
4. **Without Docker** (Python 3.12+):
   ```bash
   pip install -r requirements.txt
   python tools/demo_setup.py            # builds the demo run, exports and HTML report under data/demo
   python -m samanvay serve              # http://127.0.0.1:8000
   ```

During the live session, if the site fails mid-demo: switch to the recorded clip of the same beat (clips 1–8 of the shot list in `docs/video_script.md`), then continue on the local instance from step 3 or 4.

The landing page shows the result of the last uptime check (time and status), so a judge can see whether an outage is known.
