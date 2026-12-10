"""Static self-contained HTML report (T-39): findings, evidence crops (base64), clause cards, coverage, metrics.

One file, styled with the T-49 tokens (tokens.css + style.css inlined), no external requests, opens from file://.
    build(c, run_id, out_path, accepted_only=False, run_dir=None, input_root=None, metrics=None, image_budget=...)
CLI: python -m samanvay export --formats html ...
"""
import base64, html
from pathlib import Path

from samanvay import LABEL, evidence_store, exports

STATIC = Path(__file__).parent / "web" / "static"
IMAGE_BUDGET = 15_000_000  # bytes of base64 images; keeps the file inside the 25 MB submission zip
REPORT_CSS = """
.page { max-width: 1280px; }
.summary { display: flex; flex-wrap: wrap; gap: var(--sp-2); margin: var(--sp-3) 0; }
.rep-finding { background: var(--surface); border: 1px solid var(--border); border-radius: var(--radius); margin-bottom: var(--sp-2); }
.rep-finding > summary { display: grid; grid-template-columns: 124px 90px 1fr auto; gap: var(--sp-2); align-items: start; padding: var(--sp-2) var(--sp-3); cursor: pointer; font-size: var(--fs-sm); }
.rep-finding > summary .title { font-weight: var(--fw-semi); }
.rep-body { padding: var(--sp-3); border-top: 1px solid var(--border); display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); gap: var(--sp-4); }
.rep-body .split { padding: 0; overflow: visible; }
.cellcard table { border-collapse: collapse; margin-top: var(--sp-2); font-size: var(--fs-xs); }
.cellcard td { border: 1px solid var(--border); padding: 2px var(--sp-2); }
.cellcard td.hl { background: var(--hl-fill); outline: 2px solid var(--hl-stroke); }
.report-foot { margin-top: var(--sp-6); font-size: var(--fs-xs); color: var(--text-muted); }
@media (max-width: 1000px) { .rep-body { grid-template-columns: 1fr; } }
@media print { .rep-finding > summary { break-after: avoid; } .toolbar { display: none; } }
"""
SCRIPT = """
(function () {
  var q = document.getElementById("q"), chips = document.querySelectorAll(".chip[data-sev]");
  function apply() {
    var on = {}, t = q.value.toLowerCase();
    chips.forEach(function (c) { on[c.dataset.sev] = c.getAttribute("aria-pressed") === "true"; });
    document.querySelectorAll(".rep-finding").forEach(function (f) {
      f.hidden = !on[f.dataset.sev] || (t && f.dataset.text.indexOf(t) < 0);
    });
  }
  chips.forEach(function (c) { c.addEventListener("click", function () {
    c.setAttribute("aria-pressed", c.getAttribute("aria-pressed") === "true" ? "false" : "true"); apply(); }); });
  q.addEventListener("input", apply);
})();
"""


def _e(x):
    return html.escape("" if x is None else str(x))


def _sev_cls(r):
    return "nv" if r["status"] == "NOT_VERIFIABLE" else (r["severity"] or "nv").lower()


def _clause_html(cl):
    ok = cl["status"] == "VERIFIED"
    src = " · ".join(x for x in (cl["source_url"], cl["source_page"]) if x)
    return (f'<div class="clause{"" if ok else " unverified"}"><div><strong>{_e(cl["code"])}</strong> · edition '
            f'{_e(cl["edition"])} · cl. {_e(cl["clause_table"])} <span class="clause-status '
            f'{"verified" if ok else "unverified"}">{cl["status"]}</span></div><div class="small">{_e(cl["parameter"])}: '
            f'{_e(cl["value"])} {_e(cl["unit"])} {("(" + _e(cl["applicability"]) + ")") if cl["applicability"] else ""}'
            f'</div><div class="muted small">Source (as text): {_e(src) or "—"} · register {_e(cl["id"])}</div></div>')


class _Images:
    def __init__(self, budget):
        self.left = budget
        self.omitted = 0

    def data_uri(self, path):
        b = base64.b64encode(Path(path).read_bytes()).decode()
        if len(b) > self.left:
            self.omitted += 1
            return None
        self.left -= len(b)
        return "data:image/png;base64," + b


def _evidence_html(it, run_dir, imgs):
    where = f"sheet {it['sheet']} · cell {it['cell']}" if it.get("sheet") else (f"page {it['page']}" if it.get("page") else "")
    head = (f'<figcaption class="evidence-head"><strong>{_e(it["doc_role"] or "Document")}</strong> · {_e(where)}'
            f'{(" · " + _e(it["side"])) if it.get("side") else ""}<br><span class="muted">{_e(it["rel_path"])}</span>'
            f' <span class="muted mono">sha256 {_e((it.get("sha256") or "")[:12])}</span><br>'
            f'Value: <b>{_e(it.get("value"))} {_e(it.get("unit"))}</b>'
            f'{(" · source text “" + _e(it["text"]) + "”") if it.get("text") else ""}</figcaption>')
    body = ""
    if it["kind"] == "crop" and (p := evidence_store.png_path(run_dir, it)) and p.is_file():
        uri = imgs.data_uri(p)
        body = (f'<img src="{uri}" alt="Highlighted crop of {_e(it["doc_role"])} {_e(where)}">' if uri else
                '<p class="muted">Image omitted to keep the report small; see the evidence pack.</p>')
    elif it["kind"] == "cell":
        body = exports.cell_card_html(it["card"])
    else:
        body = f'<p class="muted">No image: {_e(it.get("reason") or "not rendered")}</p>'
    return f'<figure class="evidence">{head}<div class="evidence-body">{body}</div></figure>'


def _finding_html(r, run_dir, input_root, c, imgs, register):
    items = exports._manifest(c, r["id"], run_dir, input_root)["items"] if run_dir else []
    if not items:  # provenance without images
        items = [{**s, "kind": "none", "reason": "evidence images not rendered"} for s in r["sources"]]
    clauses = "".join(_clause_html(cl) for cl in exports.clause_cards(r["clause_ids"], register))
    params = ", ".join(f"{k} = {v}" for k, v in r["params"].items())
    kv = [("Value in DPR", r["observed"]), ("Requirement", r["required"]), ("Chainage", r["chainage"]),
          ("Confidence", "" if r["confidence"] is None else f"{r['confidence']:.2f}"), ("Rule", f"{r['rule_id']} · {r['rule_title']}"),
          ("Family", r["family"])]
    if r["status"] == "NOT_VERIFIABLE":
        kv.insert(0, ("Reason (not verifiable)", r["engine_note"] or r["message"]))
    elif r["engine_note"]:
        kv.append(("Engine note", r["engine_note"]))
    if r["severity"] != r["machine_severity"]:
        kv.append(("Machine severity", r["machine_severity"]))
    dl = "".join(f"<dt>{_e(k)}</dt><dd>{_e(v) or '—'}</dd>" for k, v in kv)
    text = " ".join([r["obs"], r["message"], r["locations"], r["rule_id"], r["family"], r["chainage"]]).lower()
    sev_txt = "Not verifiable" if r["status"] == "NOT_VERIFIABLE" else r["severity"]
    return f"""<details class="rep-finding" data-sev="{_sev_cls(r)}" data-text="{_e(text)}" id="{r['obs']}">
<summary><span class="sev sev-{_sev_cls(r)}">{_e(sev_txt)}</span><span class="mono">{r['obs']}</span>
<span class="title">{_e(r['message'])}<br><span class="small muted">{_e(r['locations'])}</span></span>
<span class="small">{_e(r['review_status'])}</span></summary>
<div class="rep-body"><div>
<span class="machine-label">{_e(r['label'])}</span>
<div class="card-sec"><h3>Values</h3><dl class="kv">{dl}</dl></div>
<div class="card-sec"><h3>Requirement</h3>{clauses or '<p>Internal consistency (no code clause).</p>'}</div>
<div class="card-sec"><h3>Why</h3><p>{_e(r['explain']) or '—'}</p>{f'<p class="small muted">Parameters: {_e(params)}</p>' if params else ''}</div>
<div class="card-sec"><h3>Suggested action</h3><p>{_e(r['action']) or '—'}</p></div>
<div class="card-sec"><h3>Officer review</h3><p>{_e(r['review_status'])}{(' · remark: ' + _e(r['remark'])) if r['remark'] else ''}</p></div>
</div><div class="split{' single' if len(items) < 2 else ''}">{''.join(_evidence_html(it, run_dir, imgs) for it in items)}</div></div>
</details>"""


def build(c, run_id, out_path, accepted_only=False, run_dir=None, input_root=None, metrics=None,
          image_budget=IMAGE_BUDGET, **kw):
    from samanvay.rules import engine
    info = exports.run_info(c, run_id)
    rows = exports.findings(c, run_id, accepted_only, statuses=("FINDING", "NOT_VERIFIABLE"), **kw)
    register, imgs = engine.load_register(), _Images(image_budget)
    fnd = [r for r in rows if r["status"] == "FINDING"]
    nv = [r for r in rows if r["status"] == "NOT_VERIFIABLE"]
    counts = {s: sum(r["severity"] == s for r in fnd) for s in exports.SEVS}
    chips = "".join(f'<button class="chip" type="button" data-sev="{s.lower()}" aria-pressed="true">{s} {counts[s]}</button>'
                    for s in exports.SEVS) + \
        f'<button class="chip" type="button" data-sev="nv" aria-pressed="true">Not verifiable {len(nv)}</button>'
    body = "".join(_finding_html(r, run_dir, input_root, c, imgs, register) for r in rows)
    cov = exports.coverage(c, run_id)
    docs = "".join(f"<tr><td>{_e(d['rel_path'])}</td><td>{_e(d['role'])}</td><td>{_e(d['pages'])}</td>"
                   f"<td>{_e(d['pages_read'])}</td><td>{_e(d['text_pages'] or 0)}</td><td>{_e(d['raster_pages'] or 0)}</td>"
                   f"<td>{_e(d['extracts'])}</td></tr>" for d in cov["documents"])
    rules = "".join(f"<tr><td>{_e(s['rule_id'])}</td><td>{_e(s['title'])}</td><td>{_e(s['examined'])}</td>"
                    f"<td>{_e(s['findings'])}</td><td>{_e(s['passes'])}</td><td>{_e(s['not_verifiable'])}</td></tr>"
                    for s in cov["rules"])
    met = "".join(f"<dt>{_e(k)}</dt><dd>{_e(v)}</dd>" for k, v in (metrics or {}).items())
    css = (STATIC / "tokens.css").read_text(encoding="utf-8") + (STATIC / "style.css").read_text(encoding="utf-8") + REPORT_CSS
    title = f"SAMANVAY report — {info['project_name']} · run {run_id}"
    omitted = (f'<p class="muted">{imgs.omitted} evidence images omitted to keep this file small; see the evidence '
               f'pack.</p>' if imgs.omitted else "")
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow"><title>{_e(title)}</title><style>{css}</style></head>
<body>
<header class="app-header"><span class="brand">SAMANVAY</span><span class="project">{_e(info['project_name'])} · run {run_id}</span>
<span class="spacer"></span><span class="badge-offline" title="{_e(exports.NO_CLOUD)}">No cloud AI · no outbound calls</span></header>
<main class="page">
<h1>DPR review report</h1>
<p><span class="machine-label">{_e(LABEL)}</span></p>
<p><strong>{_e(exports._title(info, accepted_only))}</strong>. Generated {exports._today()}. {_e(exports.NO_CLOUD)}</p>
<div class="summary">{''.join(f'<span class="sev sev-{s.lower()}">{s} {counts[s]}</span>' for s in exports.SEVS)}
<span class="sev sev-nv">Not verifiable {len(nv)}</span></div>
<h2>Findings ({len(fnd)}) and abstentions ({len(nv)})</h2>
<div class="toolbar"><div class="field"><label for="q">Search</label><input id="q" type="search" placeholder="Obs ID, text, document, chainage"></div>
<div class="chips" aria-label="Severity filter">{chips}</div></div>
{omitted}<section aria-label="Findings">{body or '<div class="state">No findings in this run.</div>'}</section>
<h2>Coverage</h2>
<table class="data"><thead><tr><th>Document</th><th>Role</th><th>Pages</th><th>Pages read</th><th>Text-layer pages</th><th>Raster pages</th><th>Extracts</th></tr></thead><tbody>{docs}</tbody></table>
<h2>Rules</h2>
<table class="data"><thead><tr><th>Rule</th><th>Title</th><th>Examined</th><th>Findings</th><th>Passes</th><th>Not verifiable</th></tr></thead><tbody>{rules}</tbody></table>
<h2>Metrics</h2>{f'<dl class="kv">{met}</dl>' if met else '<p class="muted">Not measured for this run; see the technical documentation.</p>'}
<p class="report-foot">{_e(LABEL)}. Every finding is for officer review; the officer decides. {_e(exports.NO_CLOUD)}</p>
</main>
<script>{SCRIPT}</script>
</body></html>"""
    Path(out_path).write_text(doc, encoding="utf-8")
    return out_path
