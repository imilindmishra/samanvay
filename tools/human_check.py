"""Blind human check pack: a person verifies a sample of a run's findings (about 15 minutes for 20).

  build   --db RUN.db --run N --adj ADJ.jsonl --out-dir DIR [--evidence-dir D] [--n 20] [--seed 7] [--allow-public]
          DIR/human_check_20.html  one self-contained page: per finding rule, severity, message, observed / required,
                                   action, every source and its pre-rendered evidence image(s); Right / Wrong / Unsure
                                   and a note; "Download my answers (CSV)" runs in the page (no network)
          DIR/human_check_20.csv   the same answers as a sheet to fill in instead
          DIR/human_check_key.csv  the agent's verdict per finding (TP -> RIGHT, FP -> WRONG): never in the page
  compare --answers FILE.csv --key DIR/human_check_key.csv   -> agreement n/N and Cohen's kappa

Sample: status FINDING, fixed seed; one finding per family first (every family while N allows), then the rest in
turn over the severities. Evidence images are the run's pre-rendered crops (evidence_store manifests under
<run dir>/evidence; default run dir <db dir>/runs/<run>); nothing is re-rendered. The pack is built from confidential
documents, so DIR must lie under a folder named "private" unless --allow-public is given.
"""
import argparse, csv, html, json, random, sqlite3, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from eval.adjudicate_kit import kappa  # noqa: E402
from samanvay import LABEL, evidence_store, exports  # noqa: E402
from samanvay.html_report import _Images  # noqa: E402

PAGE, SHEET, KEY = "human_check_20.html", "human_check_20.csv", "human_check_key.csv"
VERDICT = {"TP": "RIGHT", "FP": "WRONG"}   # anything else the adjudicator wrote counts as UNSURE
CHOICES = ("RIGHT", "WRONG", "UNSURE")
IMAGE_BUDGET = 40 * 1024 * 1024   # base64 bytes of crops in one page


def sample(rows, n, seed):
    """n rows: one per family first (random families when there are more than n), then round-robin over severities."""
    rng = random.Random(seed)
    pool = sorted(rows, key=lambda r: r["id"])
    rng.shuffle(pool)
    fams = sorted({r["family"] for r in pool})
    rng.shuffle(fams)
    pick = [next(r for r in pool if r["family"] == f) for f in fams[:n]]
    rest = [r for r in pool if r not in pick]
    sevs = [s for s in exports.SEVS + ("",) if any(r["severity"] == s for r in rest)]
    sevs += sorted({r["severity"] for r in rest} - set(sevs))
    while len(pick) < n and rest:
        for s in sevs:
            r = next((r for r in rest if r["severity"] == s), None)
            if r is not None and len(pick) < n:
                pick.append(r)
                rest.remove(r)
    rank = {s: i for i, s in enumerate(exports.SEVS)}
    return sorted(pick, key=lambda r: (rank.get(r["severity"], 9), r["family"], r["id"]))


def _e(x):
    return html.escape(str(x if x is not None else ""))


def _images(run_dir, fid, imgs):
    m = evidence_store.load(run_dir, fid) if run_dir else None
    out = []
    for it in (m or {}).get("items", []):
        p = evidence_store.png_path(run_dir, it) if it.get("kind") == "crop" else None
        uri = imgs.data_uri(p) if p and p.is_file() else None
        if uri:
            out.append(f'<img src="{uri}" alt="Evidence {it["n"]}: {_e(exports._loc(it))}">')
    return out


def _card(i, r, run_dir, imgs):
    fid = r["id"]
    srcs = "".join(f"<li>{_e(exports._loc(s))}"
                   f"{(' &middot; value <b>' + _e(s.get('value')) + ' ' + _e(s.get('unit')) + '</b>') if s.get('value') is not None else ''}"
                   f"{(' &middot; text &ldquo;' + _e(s['text'][:200]) + '&rdquo;') if s.get('text') else ''}</li>"
                   for s in r["sources"]) or "<li>No source reference stored</li>"
    pics = "".join(_images(run_dir, fid, imgs)) or '<p class="muted">No evidence image was pre-rendered.</p>'
    radios = "".join(f'<label><input type="radio" name="v{fid}" value="{v}"> {v.title()}</label>' for v in CHOICES)
    return (f'<section class="f" data-id="{fid}"><h2>{i}. {_e(r["rule_id"])} &middot; {_e(r["rule_title"])}</h2>'
            f'<p><span class="sev">{_e(r["severity"])}</span> &middot; {_e(r["family"])} &middot; finding {fid}</p>'
            f'<p class="msg">{_e(r["message"])}</p>'
            f'<table><tr><th>Observed</th><td>{_e(r["observed"])}</td></tr>'
            f'<tr><th>Required</th><td>{_e(r["required"])}</td></tr>'
            f'<tr><th>Suggested action</th><td>{_e(r["action"])}</td></tr></table>'
            f'<h3>Sources</h3><ul>{srcs}</ul><div class="pics">{pics}</div>'
            f'<fieldset><legend>Is this finding right?</legend>{radios}'
            f'<label class="note">Note <textarea name="n{fid}" rows="2"></textarea></label></fieldset></section>')


CSS = """body{font:15px/1.45 system-ui,sans-serif;max-width:1100px;margin:0 auto;padding:16px;color:#1b1f24}
.f{border:1px solid #c9d1d9;border-radius:6px;padding:12px 16px;margin:16px 0}.f h2{font-size:17px;margin:0 0 4px}
.sev{font-weight:700}.msg{font-weight:600}table{border-collapse:collapse}th{text-align:left;padding:2px 12px 2px 0;
vertical-align:top;white-space:nowrap}.pics img{max-width:100%;border:1px solid #c9d1d9;margin:6px 0;display:block}
fieldset{border:1px solid #c9d1d9;margin-top:8px}fieldset label{margin-right:18px}.note{display:block;margin-top:6px}
.note textarea{width:100%}.muted{color:#57606a}.label{background:#fff8c5;padding:6px 10px;border-radius:4px}
button{font-size:16px;padding:8px 16px;margin:8px 0}"""

JS = """function q(s){return '"'+String(s).replace(/"/g,'""')+'"';}
function answers(){var rows=[['finding_id','your_verdict','note']];
document.querySelectorAll('section.f').forEach(function(f){var id=f.dataset.id,
c=f.querySelector('input[name="v'+id+'"]:checked');rows.push([id,c?c.value:'',
f.querySelector('textarea[name="n'+id+'"]').value]);});return rows.map(function(r){return r.map(q).join(',');}).join('\\r\\n');}
function save(){var a=document.createElement('a');a.href=URL.createObjectURL(new Blob([answers()],{type:'text/csv'}));
a.download='human_check_answers.csv';document.body.appendChild(a);a.click();a.remove();}
document.getElementById('dl').addEventListener('click',save);"""


def build(db, run_id, adj, out_dir, evidence_dir=None, n=20, seed=7, allow_public=False):
    out = Path(out_dir).resolve()
    if not allow_public and "private" not in out.parts:
        raise SystemExit(f"refusing to write outside a 'private' folder: {out} (the pack shows confidential "
                         "documents; pass --allow-public for public data)")
    c = sqlite3.connect(f"file:{Path(db).resolve()}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    rows = sample(exports.findings(c, run_id), n, seed)
    if evidence_dir:
        d = Path(evidence_dir)
        run_dir = d.parent if d.name == "evidence" and not (d / "evidence").is_dir() else d
    else:
        run_dir = evidence_store.run_dir_for(db, run_id)
    imgs = _Images(IMAGE_BUDGET)
    cards = "".join(_card(i, r, run_dir, imgs) for i, r in enumerate(rows, 1))
    c.close()
    out.mkdir(parents=True, exist_ok=True)
    page = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Human check: {len(rows)} findings, '
            f'run {run_id}</title><style>{CSS}</style></head><body><h1>Human check: {len(rows)} findings</h1>'
            f'<p class="label">{_e(LABEL)}</p><p>For each finding, look at the sources and the evidence images and '
            'mark whether the finding is right (the documents really have this problem), wrong, or you are unsure. '
            'About 45 seconds each. Then press the button: your answers are saved as a CSV file on this computer '
            '(nothing is sent anywhere).</p><button id="dl" type="button">Download my answers (CSV)</button>'
            f'{cards}<p class="label">{_e(LABEL)}</p><script>{JS}</script></body></html>')
    (out / PAGE).write_text(page, encoding="utf-8")
    with open(out / SHEET, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["finding_id", "rule", "severity", "message", "sources", "your_verdict (RIGHT/WRONG/UNSURE)", "note"])
        for r in rows:
            w.writerow([r["id"], r["rule_id"], r["severity"], r["message"], r["locations"], "", ""])
    agent = {}
    for ln in Path(adj).read_text(encoding="utf-8").splitlines():
        d = json.loads(ln) if ln.strip() else {}
        if "verdict" in d:
            agent[int(d["finding_id"])] = d["verdict"]
    with open(out / KEY, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["finding_id", "agent_verdict", "agent_label"])
        for r in rows:
            v = agent.get(r["id"])
            w.writerow([r["id"], VERDICT.get(v, "UNSURE") if v else "", v or ""])
    return {"findings": len(rows), "images": cards.count('<img src="data:'), "page": str(out / PAGE), "sheet": str(out / SHEET), "key": str(out / KEY)}


def _read(path, col):
    """{finding_id: verdict} of a CSV; the column is matched by its leading name; blank verdicts are skipped."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rd = csv.DictReader(f)
        name = next(h for h in rd.fieldnames if h.split(" ")[0] == col)
        return {int(r["finding_id"]): r[name].strip().upper() for r in rd if (r.get(name) or "").strip()}


def compare(answers, key):
    a, k = _read(answers, "your_verdict"), _read(key, "agent_verdict")
    n, _, kap = kappa(a, k)
    agree = sum(a[i] == k[i] for i in set(a) & set(k))
    return agree, n, kap


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/human_check.py")
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build")
    b.add_argument("--db", required=True)
    b.add_argument("--run", type=int, required=True)
    b.add_argument("--adj", required=True)
    b.add_argument("--out-dir", required=True)
    b.add_argument("--evidence-dir")
    b.add_argument("--n", type=int, default=20)
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--allow-public", action="store_true")
    cp = sp.add_parser("compare")
    cp.add_argument("--answers", required=True)
    cp.add_argument("--key", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        s = build(a.db, a.run, a.adj, a.out_dir, a.evidence_dir, a.n, a.seed, a.allow_public)
        print(f"findings={s['findings']} images={s['images']} page={s['page']} sheet={s['sheet']} key={s['key']}")
    else:
        agree, n, kap = compare(a.answers, a.key)
        print(f"agreement {agree}/{n} kappa={kap}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
