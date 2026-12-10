"""Officer-format exports (T-31): observation register XLSX, NHAI-style letter DOCX, committee summary PDF,
coverage CSV, evidence pack ZIP. Every finding carries "Machine-generated: pending officer review" plus its
latest officer decision; `accepted_only=True` keeps officer-accepted/modified findings only (the final letter).

    export_all(c, run_id, out_dir, formats=FORMATS, accepted_only=False, run_dir=None, input_root=None)
        -> {"xlsx": path, "docx": path, "pdf": path, "csv": path, "zip": path, "html": path}
    to_xlsx / to_docx / to_pdf / to_csv / evidence_pack(c, run_id, path, ...)   one format each
    findings(c, run_id, ...)   the effective finding rows every format (and the HTML report) uses
CLI: python -m samanvay export --db DB --run N --out DIR [--final] [--formats xlsx,docx,...] [--input DIR]
"""
import csv, html, io, json, re, sqlite3, zipfile
from datetime import datetime, timezone
from pathlib import Path

from samanvay import LABEL, docnames, evidence_store
from samanvay.chainage import format_ch

SEVS = ("Critical", "Major", "Minor", "Advisory")
FORMATS = ("xlsx", "docx", "pdf", "csv", "zip", "html")
DECIDED = {"ACCEPT": "Accepted", "MODIFY": "Modified", "REJECT": "Rejected"}
NO_CLOUD = "SAMANVAY makes no cloud calls and uses no cloud AI."
_MOD = re.compile(r"Modified text: (.*?)(?:\nRemark: (.*))?\Z", re.S)


def obs_id(fid):
    return f"OBS-{int(fid):04d}"


def modify_reason(new_text, remark):
    """How a MODIFY with changed text is stored in review.reason (inside the hash chain)."""
    return f"Modified text: {new_text}" + (f"\nRemark: {remark}" if remark else "") if new_text else remark


def split_reason(reason):
    """(modified text or None, remark) from a review.reason."""
    m = _MOD.match(reason or "")
    return (m.group(1), m.group(2) or "") if m else (None, reason or "")


def run_info(c, run_id):
    r = c.execute("SELECT * FROM run WHERE id=?", (run_id,)).fetchone()
    info = dict(r) if r else {"id": run_id}
    try:
        p = c.execute("SELECT name FROM project WHERE id=?", (info.get("project_id"),)).fetchone()
    except sqlite3.OperationalError:  # store without the web tables
        p = None
    info["project_name"] = p[0] if p else (info.get("project_id") or "Unassigned project")
    return info


def latest_decisions(c, run_id, table="review", officer=None):
    """{finding_id: latest ACCEPT/MODIFY/REJECT row} (NOTE rows do not decide; a latest REOPEN = undone = no decision)."""
    assert table in ("review", "sandbox_review")
    q = (f"SELECT * FROM {table} WHERE id IN (SELECT MAX(id) FROM {table} WHERE verdict!='NOTE'"
         " AND finding_id IN (SELECT id FROM finding WHERE run_id=?)" + (" AND officer=?" if officer else "")
         + " GROUP BY finding_id)")
    return {r["finding_id"]: dict(r) for r in c.execute(q, [run_id] + ([officer] if officer else []))
            if r["verdict"] != "REOPEN"}


def _loc(s):
    where = f"{s['sheet']}!{s['cell']}" if s.get("sheet") else (f"p.{s['page']}" if s.get("page") else "")
    role = docnames.NAMES.get(s.get("doc_role"), s.get("doc_role"))
    role = role[:1].upper() + role[1:] if role else role
    return " · ".join(x for x in (role, s.get("rel_path"), s.get("section"), where) if x)


def findings(c, run_id, accepted_only=False, review_table="review", officer=None, statuses=("FINDING",)):
    dec = latest_decisions(c, run_id, review_table, officer)
    q = (f"SELECT f.*, r.family, r.title AS rule_title, r.params_json, r.clause_ids FROM finding f LEFT JOIN rule r ON r.id=f.rule_id"
         f" WHERE f.run_id=? AND f.status IN ({','.join('?' * len(statuses))})")
    out = []
    for f in c.execute(q, [run_id, *statuses]).fetchall():
        d = dec.get(f["id"])
        verdict = d["verdict"] if d else None
        if accepted_only and verdict not in ("ACCEPT", "MODIFY"):
            continue
        new_text, remark = split_reason(d["reason"]) if d else (None, "")
        meta = json.loads(f["params_json"] or "{}")
        srcs = evidence_store.sources(c, f["id"])
        out.append({
            "id": f["id"], "obs": obs_id(f["id"]), "rule_id": f["rule_id"], "family": f["family"] or "",
            "rule_title": f["rule_title"] or "", "status": f["status"],
            "severity": (d and d["new_severity"]) or f["severity"] or "", "machine_severity": f["severity"] or "",
            "message": new_text or f["message"] or f["rule_title"] or "", "machine_message": f["message"] or "",
            "observed": f["observed_value"] or "", "required": f["required_value"] or "", "action": f["action"] or "",
            "engine_note": f["reason"] or "", "chainage": format_ch(f["key_chainage_m"]),
            "confidence": f["confidence"], "label": f["label"] or LABEL, "explain": meta.get("explain", ""),
            "params": meta.get("params", {}), "clause_ids": json.loads(f["clause_ids"] or "[]"), "verdict": verdict, "officer": d["officer"] if d else "",
            "review_ts": d["ts"] if d else "", "remark": remark,
            "review_status": f"{DECIDED[verdict]} by {d['officer']} ({d['ts'][:10]})" if d else "Pending officer review",
            "sources": srcs, "documents": ", ".join(dict.fromkeys(s["rel_path"] or s["doc_role"] or "" for s in srcs)),
            "locations": "; ".join(_loc(s) for s in srcs)})
    rank = {s: i for i, s in enumerate(SEVS)}
    out.sort(key=lambda r: (r["status"] != "FINDING", rank.get(r["severity"], 9), -(r["confidence"] or 0), r["id"]))
    return out


def clause_cards(clause_ids, register=None):
    """Register rows a finding relies on, with status VERIFIED only when verified and signed off (engine rule)."""
    from samanvay.rules import engine
    reg = engine.load_register() if register is None else register
    keep = ("id", "code", "edition", "clause_table", "parameter", "value", "unit", "applicability", "source_url",
            "source_page")
    return [{**{k: reg[cid].get(k) or "" for k in keep},
             "status": "VERIFIED" if engine.clause_ok(reg[cid]) else "UNVERIFIED"} for cid in clause_ids if cid in reg]


def coverage(c, run_id):
    docs = [dict(r) for r in c.execute(
        "SELECT d.id, d.rel_path, d.role, d.kind, d.pages, COUNT(p.no) AS pages_read,"
        " SUM(CASE WHEN p.text_chars > 0 THEN 1 ELSE 0 END) AS text_pages,"
        " SUM(CASE WHEN p.kind='raster' THEN 1 ELSE 0 END) AS raster_pages,"
        " (SELECT COUNT(*) FROM extract x WHERE x.doc_id=d.id) AS extracts"
        " FROM document d LEFT JOIN page p ON p.doc_id=d.id WHERE d.run_id=? GROUP BY d.id ORDER BY d.id", (run_id,))]
    rules = [dict(r) for r in c.execute(
        "SELECT s.*, r.title, r.family FROM rule_stat s LEFT JOIN rule r ON r.id=s.rule_id WHERE s.run_id=?"
        " ORDER BY s.rule_id", (run_id,))]
    return {"documents": docs, "rules": rules}


def _title(info, accepted_only):
    kind = "Final: officer-accepted findings only" if accepted_only else "DRAFT: not every finding is officer-decided"
    return f"{info['project_name']} · run {info['id']} · {kind}"


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


# ---------------- XLSX: observation register ----------------
REGISTER_COLS = [("S.No", 6), ("Obs ID", 10), ("Severity", 10), ("Observation (deficiency)", 48),
                 ("Volume / document", 26), ("Location (section · page / sheet!cell)", 34), ("Chainage", 10),
                 ("Value in DPR", 22), ("Requirement (value — code, edition, clause)", 40),
                 ("Suggested compliance action", 40), ("Rule", 9), ("Confidence", 10), ("Evidence ref", 16),
                 ("Review status", 26), ("Officer verdict", 12), ("Officer remark", 30),
                 ("Consultant compliance", 30), ("NHAI remark", 30), ("Label", 34)]


def to_xlsx(c, run_id, path, accepted_only=False, **kw):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    info, rows = run_info(c, run_id), findings(c, run_id, accepted_only, **kw)
    wb = Workbook()
    ws = wb.active
    ws.title = "Observations"
    ws["A1"] = f"Observation register — {_title(info, accepted_only)}"
    ws["A1"].font = Font(bold=True, size=12)
    ws["A2"] = f"{LABEL}. {NO_CLOUD} Generated {_today()}."
    ws.append([])
    ws.append([h for h, _ in REGISTER_COLS])
    hdr = 4
    for i, (_, wdt) in enumerate(REGISTER_COLS, 1):
        cell = ws.cell(row=hdr, column=i)
        cell.font, cell.fill = Font(bold=True), PatternFill("solid", fgColor="E6EDF5")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[cell.column_letter].width = wdt
    verdict_word = {"ACCEPT": "Accept", "MODIFY": "Modify", "REJECT": "Reject"}
    for n, r in enumerate(rows, 1):
        ws.append([n, r["obs"], r["severity"], r["message"], r["documents"], r["locations"], r["chainage"],
                   r["observed"], r["required"], r["action"], r["rule_id"], r["confidence"],
                   f"evidence/{r['obs']}/", r["review_status"], verdict_word.get(r["verdict"], "Pending"),
                   r["remark"], "", "", r["label"]])
        for cell in ws[ws.max_row]:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    last = max(ws.max_row, hdr + 1)
    dv = DataValidation(type="list", formula1='"Pending,Accept,Modify,Reject"', allow_blank=True)
    ws.add_data_validation(dv)
    vcol = ws.cell(row=hdr, column=15).column_letter
    dv.add(f"{vcol}{hdr + 1}:{vcol}{last}")
    ws.freeze_panes = ws.cell(row=hdr + 1, column=3)
    ws.auto_filter.ref = f"A{hdr}:{ws.cell(row=hdr, column=len(REGISTER_COLS)).column_letter}{last}"
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{hdr}:{hdr}"
    cov = coverage(c, run_id)
    wc = wb.create_sheet("Coverage")
    wc.append(["Documents", "", LABEL])
    wc.append(["Document", "Role", "Kind", "Pages", "Pages read", "Text-layer pages", "Raster pages", "Extracts"])
    for d in cov["documents"]:
        wc.append([d["rel_path"], d["role"], d["kind"], d["pages"], d["pages_read"], d["text_pages"] or 0,
                   d["raster_pages"] or 0, d["extracts"]])
    wc.append([])
    wc.append(["Rule", "Title", "Family", "Examined", "Findings", "Passes", "Not verifiable"])
    for s in cov["rules"]:
        wc.append([s["rule_id"], s["title"], s["family"], s["examined"], s["findings"], s["passes"], s["not_verifiable"]])
    wb.save(path)
    return path


# ---------------- DOCX: observation letter ----------------
GROUP_MIN = 8   # same as the review list (review.js)
def to_docx(c, run_id, path, accepted_only=False, **kw):
    from samanvay.docx_min import Docx
    info, rows = run_info(c, run_id), [r for r in findings(c, run_id, accepted_only, **kw) if r["verdict"] != "REJECT"]
    d = Docx()
    if not accepted_only:
        d.para("DRAFT — not every observation below has been decided by an officer", bold=True, align="center")
    d.para(LABEL, italic=True, align="center")
    d.para("No.: ______________________                                        Date: ______________")
    d.para("To\nThe Team Leader\n<Name of the DPR consultant>\n<Address>")
    d.para(f"Subject: Observations on the Detailed Project Report — {info['project_name']} (review run {info['id']}).",
           bold=True)
    d.para("Sir/Madam,")
    d.para("The DPR submitted for the above project has been examined. The observations listed below are to be "
           "complied with point-wise. Please submit a compliance report quoting each observation number, with the "
           "corrected pages, schedules or drawings.")
    if not rows:
        d.para("No observations." if accepted_only else "No open machine-generated observations.")
    n = 0
    for sev in SEVS:
        group = [r for r in rows if r["severity"] == sev]
        if not group:
            continue
        d.heading(f"{sev} observations ({len(group)})")
        # a rule with GROUP_MIN or more observations of this severity is listed once, one line per observation
        per_rule = {}
        for r in group:
            per_rule.setdefault(r["rule_id"], []).append(r)
        done = set()
        for r in group:
            same = per_rule[r["rule_id"]]
            if len(same) >= GROUP_MIN:
                if r["rule_id"] in done:
                    continue
                done.add(r["rule_id"])
                d.para(f"{same[0]['rule_title'] or r['rule_id']} — {len(same)} observations of the same kind",
                       bold=True)
                for x in same:
                    n += 1
                    d.para(f"{n}. [{x['obs']}] {x['message']}" + (f" · chainage {x['chainage']}" if x["chainage"] else "")
                           + (f" — compliance: {x['action']}" if x["action"] else "") + f" · {x['review_status']}")
                continue
            n += 1
            lines = [f"{n}. [{r['obs']}] {r['message']}",
                     f"Reference: {r['locations'] or '—'}" + (f" · chainage {r['chainage']}" if r["chainage"] else ""),
                     f"Value in DPR: {r['observed'] or '—'}", f"Requirement: {r['required'] or '—'}"]
            if r["action"]:
                lines.append(f"Compliance required: {r['action']}")
            if r["remark"]:
                lines.append(f"Officer remark: {r['remark']}")
            lines.append(f"{r['review_status']} · {r['label']}")
            d.para("\n".join(lines))
    d.para("Yours faithfully,\n\n\n(Name)\n(Designation), National Highways Authority of India")
    d.heading("Annexure: observation register")
    d.table([["S.No", "Obs ID", "Severity", "Observation", "Reference", "Value in DPR", "Requirement",
              "Consultant compliance"]] +
            [[str(i), r["obs"], r["severity"], r["message"], r["locations"], r["observed"], r["required"], ""]
             for i, r in enumerate(rows, 1)])
    d.para(f"{LABEL}. {NO_CLOUD}", italic=True, size=8)
    return d.save(path)


# ---------------- PDF: committee summary ----------------
def _e(x):
    return html.escape("" if x is None else str(x))


def to_pdf(c, run_id, path, accepted_only=False, metrics=None, **kw):
    import pymupdf
    info = run_info(c, run_id)
    rows = findings(c, run_id, accepted_only, statuses=("FINDING", "NOT_VERIFIABLE"), **kw)
    fnd = [r for r in rows if r["status"] == "FINDING"]
    nv = len(rows) - len(fnd)
    count = lambda sev, pred: sum(1 for r in fnd if r["severity"] == sev and pred(r))
    tab = "".join(
        f"<tr><td>{s}</td><td>{count(s, lambda r: True)}</td><td>{count(s, lambda r: not r['verdict'])}</td>"
        f"<td>{count(s, lambda r: r['verdict'] in ('ACCEPT', 'MODIFY'))}</td>"
        f"<td>{count(s, lambda r: r['verdict'] == 'REJECT')}</td></tr>" for s in SEVS)
    top = [r for r in fnd if r["severity"] == "Critical" and r["verdict"] != "REJECT"][:5] or \
          [r for r in fnd if r["severity"] == "Major" and r["verdict"] != "REJECT"][:5]
    top_html = "".join(f"<li><b>{_e(r['obs'])}</b> ({_e(r['severity'])}) {_e(r['message'])} — "
                       f"<i>{_e(r['locations'] or r['documents'])}</i> · {_e(r['review_status'])}</li>" for r in top)
    cov = coverage(c, run_id)
    pages = sum(d["pages"] or 0 for d in cov["documents"])
    read = sum(d["pages_read"] or 0 for d in cov["documents"])
    ex = sum(s["examined"] or 0 for s in cov["rules"])
    if metrics:
        acc = ", ".join(f"{k} {v}" for k, v in metrics.items())
    else:
        acc = "Not measured for this run; see the technical documentation for the evaluated precision and recall."
    officers = sorted({r["officer"] for r in rows if r["officer"]})
    last = max((r["review_ts"] for r in rows if r["review_ts"]), default="")
    who = (f"Decisions recorded by: {', '.join(officers)} (latest {last[:10]})." if officers
           else "No officer decisions recorded yet.")
    body = f"""
<h2>Committee summary — {_e(info['project_name'])}</h2>
<p><b>{_e(_title(info, accepted_only))}</b><br/><i>{_e(LABEL)}.</i> {_e(NO_CLOUD)} Generated {_today()}.</p>
<h4>Observations by severity</h4>
<table border="1" cellpadding="3"><tr><th>Severity</th><th>Total</th><th>Pending</th><th>Accepted / modified</th>
<th>Rejected</th></tr>{tab}</table>
<p>Not verifiable (the tool abstained, reason recorded): {nv}.</p>
<h4>Top items</h4><ol>{top_html or '<li>None.</li>'}</ol>
<h4>Coverage</h4>
<p>{len(cov['documents'])} documents, {pages} pages ({read} pages read); {len(cov['rules'])} rules run,
{ex} items examined.</p>
<h4>Tool accuracy</h4><p>{_e(acc)}</p>
<h4>Officer review</h4><p>{_e(who)}</p>
"""
    css = "* {font-family: sans-serif; font-size: 10px;} h2 {font-size: 15px;} h4 {font-size: 11px; margin-top: 8px;}"
    story = pymupdf.Story(html=body, user_css=css)
    rect = pymupdf.paper_rect("a4")
    w = pymupdf.DocumentWriter(str(path))
    more = 1
    while more:
        dev = w.begin_page(rect)
        more, _ = story.place(rect + (40, 40, -40, -40))
        story.draw(dev)
        w.end_page()
    w.close()
    return path


# ---------------- CSV: coverage ----------------
def to_csv(c, run_id, path, **_):
    cov = coverage(c, run_id)
    cols = ["kind", "id", "name", "role_or_family", "pages", "pages_read", "text_pages", "raster_pages", "extracts",
            "examined", "findings", "passes", "not_verifiable", "label"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for d in cov["documents"]:
            w.writerow(["document", d["id"], d["rel_path"], d["role"], d["pages"], d["pages_read"], d["text_pages"] or 0,
                        d["raster_pages"] or 0, d["extracts"], "", "", "", "", LABEL])
        for s in cov["rules"]:
            w.writerow(["rule", s["rule_id"], s["title"], s["family"], "", "", "", "", "", s["examined"], s["findings"],
                        s["passes"], s["not_verifiable"], LABEL])
    return path


# ---------------- ZIP: evidence pack ----------------
def cell_card_html(card):
    """Self-contained HTML table for an XLSX cell card; the target cell is marked class 'hl'."""
    if not card:
        return ""
    rows = "".join("<tr>" + "".join(
        f'<td class="{"hl" if v["ref"] == card["cell"] else ""}" title="{_e(v["ref"])}">{_e(v["value"])}</td>'
        for v in row) + "</tr>" for row in card["neighbours"])
    f = f" · formula <code>{_e(card['formula'])}</code>" if card.get("formula") else ""
    return (f'<div class="cellcard"><div>Sheet <b>{_e(card["sheet"])}</b> · cell <b>{_e(card["cell"])}</b> · value '
            f'<b>{_e(card["cached_value"])}</b>{f} · row “{_e(card["row_label"])}”'
            f'{" · hidden sheet" if card.get("hidden_sheet") else ""}</div><table>{rows}</table></div>')


def _safe(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s or ""))[:40]


def _manifest(c, fid, run_dir, input_root):
    if run_dir is None:
        return {"items": []}
    if input_root is not None:
        return evidence_store.ensure_evidence(c, fid, input_root, run_dir)
    return evidence_store.load(run_dir, fid) or {"items": []}


def evidence_pack(c, run_id, path, accepted_only=False, run_dir=None, input_root=None, **kw):
    rows = findings(c, run_id, accepted_only, statuses=("FINDING", "NOT_VERIFIABLE"), **kw)
    index = io.StringIO()
    iw = csv.writer(index)
    iw.writerow(["obs_id", "n", "file", "document", "location", "kind", "reason"])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", f"SAMANVAY evidence pack, run {run_id}.\n{LABEL}.\nOne folder per observation "
                                 "(Obs ID); index.csv lists every evidence item. Contains project content: keep "
                                 "it with the project, do not publish.\n")
        for r in rows:
            items = _manifest(c, r["id"], run_dir, input_root)["items"]
            for it in items:
                stem = f"{r['obs']}/{it['n']}_{_safe(it['doc_role'])}"
                name = ""
                if it["kind"] == "crop" and (p := evidence_store.png_path(run_dir, it)) and p.is_file():
                    name = f"{stem}_p{it['page']}.png"
                    z.write(p, name)
                elif it["kind"] == "cell":
                    name = f"{stem}_{_safe(it['sheet'])}_{_safe(it['cell'])}.html"
                    z.writestr(name, f"<!DOCTYPE html><meta charset='utf-8'><style>td{{border:1px solid #999;"
                                     f"padding:2px 6px}} .hl{{background:#ffe08a}}</style><p>{_e(LABEL)}</p>"
                                     + cell_card_html(it["card"]))
                iw.writerow([r["obs"], it["n"], name, it["rel_path"], _loc(it), it["kind"], it.get("reason") or ""])
            if not items:
                iw.writerow([r["obs"], "", "", "", "", "none", "no evidence facts recorded"])
        z.writestr("index.csv", index.getvalue())
    return path


# ---------------- all ----------------
def export_all(c, run_id, out_dir, formats=FORMATS, accepted_only=False, run_dir=None, input_root=None, metrics=None,
               **kw):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    tag = f"run{run_id}" + ("_final" if accepted_only else "_draft")
    names = {"xlsx": f"observation_register_{tag}.xlsx", "docx": f"observation_letter_{tag}.docx",
             "pdf": f"committee_summary_{tag}.pdf", "csv": f"coverage_run{run_id}.csv",
             "zip": f"evidence_pack_{tag}.zip", "html": f"report_{tag}.html"}
    res = {}
    for fmt in formats:
        p = out / names[fmt]
        if fmt == "xlsx":
            to_xlsx(c, run_id, p, accepted_only, **kw)
        elif fmt == "docx":
            to_docx(c, run_id, p, accepted_only, **kw)
        elif fmt == "pdf":
            to_pdf(c, run_id, p, accepted_only, metrics=metrics, **kw)
        elif fmt == "csv":
            to_csv(c, run_id, p)
        elif fmt == "zip":
            evidence_pack(c, run_id, p, accepted_only, run_dir=run_dir, input_root=input_root, **kw)
        elif fmt == "html":
            from samanvay import html_report
            html_report.build(c, run_id, p, accepted_only=accepted_only, run_dir=run_dir, input_root=input_root,
                              metrics=metrics, **kw)
        else:
            raise ValueError(f"unknown format {fmt}")
        res[fmt] = str(p)
    return res


def add_args(p):
    p.add_argument("--db", required=True)
    p.add_argument("--run", type=int, required=True)
    p.add_argument("--out", required=True, help="output folder")
    p.add_argument("--final", action="store_true", help="officer-accepted/modified findings only")
    p.add_argument("--formats", default=",".join(FORMATS))
    p.add_argument("--input", help="folder with the run's documents (renders evidence images not yet rendered)")
    p.add_argument("--run-dir", help="evidence folder root (default <db folder>/runs/<run>)")


def cli(ns):
    from samanvay import db
    res = export_all(db.connect(ns.db), ns.run, ns.out, [f.strip() for f in ns.formats.split(",") if f.strip()],
                     ns.final, ns.run_dir or evidence_store.run_dir_for(ns.db, ns.run), ns.input)
    for k, v in res.items():
        print(f"{k}={v}")
    return 0
