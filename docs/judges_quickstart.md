# SAMANVAY: judges' quickstart

**Link:** https://$DOMAIN  (no sign-in needed for the open demo)

SAMANVAY checks a highway DPR package against itself and against the IRC/MoRTH clauses and shows each
disagreement with the page or cell on both sides. Every finding is labelled "Machine-generated: pending officer
review". SAMANVAY makes no cloud calls and uses no cloud AI.

## The 60-second path

1. Open https://$DOMAIN and click **Open the demo project**. The NH-52 project opens, already processed: no upload,
   no waiting.
2. Type `194+825` into **Search findings** (or press `/`). The finding opens with both source pages side by side,
   the conflicting values highlighted, and the rule and clause card above them (finding 1 below).
3. Other read-only, pre-processed projects: https://$DOMAIN/#/projects (NH-515 Pkg-3 with its GAD drawings,
   NH-744A, a synthetic package).
4. On the synthetic package, the **Agreement** screen shows each figure the package states more than once (cost, design speed,
   traffic, length) in every document that states it; a red cell differs and opens its evidence.
5. To try accept / modify / reject (keys `A`, `M`, `R`), sign in with a judge account (below). Judges' decisions go
   to a practice sandbox, never to the official review log.

## The three findings to open first

| # | Project | Search for | What it shows |
|---|---|---|---|
| 1 | NH-52 | `194+825` | **Headline.** The major bridge at km 194.825 is 8.40 m wide in Schedule A and 8.45 m in Schedule B: the two contract schedules disagree (rule C04). |
| 2 | NH-515 Pkg-3 | `C04-GAD` | A GAD drawing against Schedule B: the span arrangement of the minor bridge at km 58.215 in Schedule B does not match its GAD sheet (rule C04-GAD; title-block OCR finds the GAD sheets in the drawing volume). |
| 3 | NH-52 | `185+950` | Schedule B's typical-cross-section rows leave a 100 m gap at km 185.950 (rule C02); a nearby row runs backwards, From > To (rule C23). |

All three come from public tender documents (NHIDCL / NHAI websites), processed by the same pipeline as an upload.

## Judge accounts (hackathon sample)

The hackathon sample is on the site only in the login-only project **NHAI sample** (Indian-region server, not
indexed, deleted after the results). The three judge user names and passwords are in `00_README.pdf` inside the
submission zip; they are not in the source code or on the website. Sign in (top right), then choose **Projects →
NHAI sample**. Judge accounts can read and practise decisions; practice decisions are cleared every night.

## Self-hosting in three commands

On any Linux machine with Docker (4 vCPU / 16 GB recommended), from the unpacked source (`04_Source_Code.zip`):

```bash
cd samanvay && export DOMAIN=localhost
docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml exec -T web python -m samanvay user add admin --role admin   # prints a password
```

Then open https://localhost (Caddy's local certificate; accept it once). The synthetic demo project is created on
first start; for your own server name set `DOMAIN` to it. Details: `deploy/README.md`.
