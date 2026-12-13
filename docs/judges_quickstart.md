# SAMANVAY: judges' quickstart

**Link:** https://8-231-81-202.sslip.io  (no sign-in needed for the open demo)

SAMANVAY checks a highway DPR package against itself and against the IRC/MoRTH clauses and shows each
disagreement with the page or cell on both sides. Every finding is labelled "Machine-generated: pending officer
review". SAMANVAY makes no cloud calls and uses no cloud AI.

## The 60-second path

1. Open https://8-231-81-202.sslip.io and click **Open the demo project**. It opens already processed: no upload,
   no waiting. The demo is a synthetic DPR package with planted errors, so nothing in it is confidential.
2. Type `18+420` into the search box (or press `/`). The finding opens with both sources side by side, the
   conflicting values highlighted, and the rule it relies on (finding 1 below).
3. The bars above the list show where findings sit along the road. Click a bar to see only that stretch.
4. Open **Agreement**: each figure the package states more than once (cost, design speed, traffic, length) in
   every document that states it. A cell marked "Differs" opens its finding.
5. Open **Coverage** to see which documents and pages were read and which checks ran.
6. To try accept / modify / reject (keys `A`, `M`, `R`) and Undo, sign in with a judge account (below). Judges'
   decisions go to a practice sandbox, never to the official review log.
7. Click **Export** to download the observation register and the letter.

## The three findings to open first

| # | Search for | What it shows |
|---|---|---|
| 1 | `18+420` | **Across documents.** A box culvert at km 18+420 is in Schedule B but missing from the cost estimate. |
| 2 | `23+419` | **Against the code.** A curve with a 230 m radius, below the 250 m absolute minimum; the clause card shows the source. |
| 3 | `27+900` | **Against the code.** A vehicular underpass with 5 m vertical clearance where 5.5 m is the minimum. |

The same pipeline processes an uploaded package. Results on the real reference DPR and on three public tender
packages (including the NH-52 bridge that is 8.40 m wide in Schedule A and 8.45 m in Schedule B) are in the
technical document.

## Judge accounts

Three judge user names and passwords are in `00_README.pdf` inside the submission zip; they are not in the source
code or on the website. Sign in (top right), then open the demo project. Judge accounts can read and practise
decisions; practice decisions are cleared every night.

## Self-hosting in three commands

On any Linux machine with Docker (4 vCPU / 16 GB recommended), from the unpacked source (`04_Source_Code.zip`):

```bash
cd samanvay && export DOMAIN=localhost
docker compose -f deploy/compose.yaml up -d --build
docker compose -f deploy/compose.yaml exec -T web python -m samanvay user add admin --role admin   # prints a password
```

Then open https://localhost (Caddy's local certificate; accept it once). The synthetic demo project is created on
first start; for your own server name set `DOMAIN` to it. Details: `deploy/README.md`.
