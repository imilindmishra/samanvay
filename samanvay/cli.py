"""`python -m samanvay run <folder>`: ingest + extract each file in a worker process, then rules → findings.

run(input_dir, db_path=None, out_dir=None, workers=None, progress=None) -> summary dict.
Each file is role-detected and extracted in a forked worker into its own in-memory DB (smallest files first, so
the schedules land early); the parent stores the document/page rows and merges the extract/fact rows.
A crashed or killed extractor never fails the run: the file is listed under timings["crashed_docs"].
A document that cannot be read (password-protected, damaged, a scan without a text layer) is kept with its plain reason
under timings["unreadable_docs"] and in the "extracted" progress event; the other documents are still checked. A folder
with no document, or none readable, raises BadInput and leaves no run behind (nothing to show as a normal run).
Until the first finding appears, single-document rules (FIRST_RULES) run after each file — that is the time to
first findings (ttff_s). Cross-document rules wait for the final pass, so early results are never "missing from
X" artefacts of a half-read package. The final pass runs every rule and replaces earlier rows.
"""
import json, os, sys, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from multiprocessing import get_context
from pathlib import Path

from samanvay import __version__, db, ingest

ROOT = Path(__file__).resolve().parent.parent
FIRST_RULES = ["C02", "C05", "C06", "C18", "C23", "C24", "C24-BOQ", "C38", "C41"]  # single-document checks
EXTRACT_COLS = ("page", "section", "sheet", "cell", "bbox", "extractor", "agreement", "text")
FACT_COLS = ("entity", "key_chainage_m", "key_struct", "attribute", "value", "unit", "confidence", "source_role")
CELL_COLS = ("tpage", "tbl", "row_no", "col_no", "page", "header", "text", "num")
DOC_COLS = ("sha256", "role", "role_score", "kind", "pages", "bytes")


class BadInput(ValueError):
    """The package cannot be checked at all; str(e) is the user-facing message, code goes to job.error_code."""
    def __init__(self, msg, code):
        super().__init__(msg)
        self.code = code


def _process(path):
    """Worker: detect role + every matching extractor on one file. Returns (doc, pages, extracts, facts, stats, cells)."""
    from samanvay.extract_all import run_extractors
    t = time.time()
    info = ingest.detect(path)
    doc = {"sha256": ingest.sha256_file(path), "role": info["role"], "role_score": round(info["score"], 3),
           "kind": info["kind"], "pages": info["n_pages"], "bytes": Path(path).stat().st_size}
    stats = {"ingest_s": round(time.time() - t, 2)}
    if info.get("reason"):
        stats["not_read"] = info["reason"]
    c = db.connect(":memory:")
    did = db.insert_document(c, rel_path=Path(path).name, **doc)
    row = c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone()
    stats.update(run_extractors(c, row, path, info.get("sections")))
    if info.get("sections"):
        stats["sections"] = ",".join(r[-1] for r in info["sections"])
    ex = [tuple(r) for r in c.execute(f"SELECT id, {', '.join(EXTRACT_COLS)} FROM extract")]
    fa = [tuple(r) for r in c.execute(f"SELECT extract_id, {', '.join(FACT_COLS)} FROM fact")]
    cells = [tuple(r) for r in c.execute(f"SELECT {', '.join(CELL_COLS)} FROM table_cell")]
    return doc, info["pages"], ex, fa, stats, cells


def _store(c, run_id, rel, doc, pages, ex_rows, fact_rows, cells=()):
    doc_id = db.insert_document(c, run_id=run_id, rel_path=rel, **doc)
    for pg in pages:
        db.insert_page(c, doc_id=doc_id, no=pg["no"], w=pg["w"], h=pg["h"], text_chars=pg["text_chars"],
                       kind=pg["kind"], section=pg["section"], role=pg.get("role", doc["role"]))
    ids = {}
    for r in ex_rows:
        ids[r[0]] = c.execute(f"INSERT INTO extract (doc_id, {', '.join(EXTRACT_COLS)}) VALUES "
                              f"({','.join('?' * (len(EXTRACT_COLS) + 1))})", (doc_id,) + tuple(r[1:])).lastrowid
    c.executemany(f"INSERT INTO fact (extract_id, {', '.join(FACT_COLS)}) VALUES ({','.join('?' * (len(FACT_COLS) + 1))})",
                  [(ids.get(r[0]),) + tuple(r[1:]) for r in fact_rows])
    c.executemany(f"INSERT INTO table_cell (doc_id, {', '.join(CELL_COLS)}) VALUES ({','.join('?' * (len(CELL_COLS) + 1))})",
                  [(doc_id,) + tuple(r) for r in cells])
    c.commit()
    return doc_id


def run(input_dir, db_path=None, out_dir=None, workers=None, progress=None, project_id=None):
    from samanvay.rules.engine import run_rules, export_jsonl
    t0 = time.time()
    say = progress or (lambda *a: None)
    input_dir = Path(input_dir)
    db_path = Path(db_path or os.environ.get("SAMANVAY_DB") or ROOT / "data" / "samanvay.db")
    files = ingest.walk(input_dir) if input_dir.is_dir() else []
    if not any(p.suffix.lower() in ingest.EXT_KIND for p in files):
        raise BadInput(f"no PDF, Excel, PowerPoint or KMZ document found in {input_dir.name or input_dir}",
                       "no_documents")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    c = db.connect(str(db_path))
    run_id = db.insert_run(c, project_id=project_id or input_dir.name, started=datetime.now().isoformat(timespec="seconds"),
                           code_version=__version__)
    # presentations first (package parameters in < 1 s), then smallest first so the schedules land early
    files = sorted(files, key=lambda p: (p.suffix.lower() != ".pptx", p.stat().st_size))
    tm = {"docs": {}, "crashed_docs": [], "unreadable_docs": {}, "ttff_s": None}
    readable = 0
    first = None
    workers = workers or int(os.environ.get("SAMANVAY_WORKERS", "2"))
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("fork")) as pool:
        futs = {pool.submit(_process, str(p)): p for p in files}
        for f in as_completed(futs):
            p = futs[f]
            rel = str(p.relative_to(input_dir))
            try:
                doc, pages, ex_rows, fact_rows, stats, cells = f.result()
            except Exception as e:  # worker killed (e.g. out of memory): keep the file as NOT READ
                doc = {"sha256": ingest.sha256_file(p), "role": "UNKNOWN", "role_score": 0, "kind": "other",
                       "pages": 0, "bytes": p.stat().st_size}
                pages, ex_rows, fact_rows, stats, cells = [], [], [], {"error": type(e).__name__}, []
                if p.suffix.lower() in ingest.EXT_KIND:
                    stats["not_read"] = "the reader stopped on this file (too large or damaged)"
            d = _store(c, run_id, rel, doc, pages, ex_rows, fact_rows, cells)
            if "error" in stats or any(isinstance(v, str) and v.startswith("error:") for v in stats.values()):
                tm["crashed_docs"].append(rel)
            tm["docs"][d] = {"role": doc["role"], "facts": len(fact_rows),
                             **{k: v for k, v in stats.items() if not isinstance(v, dict)}}
            reason = stats.get("not_read")
            if reason:
                tm["unreadable_docs"][rel] = reason
            if doc["kind"] != "other" and (not reason or fact_rows):   # a scan read by OCR counts as read
                readable += 1
            say("extracted", rel, doc["role"], *([reason] if reason else []))
            if first is None and readable:
                s = run_rules(c, run_id, only=FIRST_RULES)
                if s["findings"]:
                    tm["ttff_s"], first = round(time.time() - t0, 2), s["findings"]
                    say("first findings", first)
    if not readable:   # nothing could be read: no run to show; the reasons go to the user
        _drop_run(c, run_id)
        c.close()
        raise BadInput("no readable document: " + "; ".join(f"{k} ({v})" for k, v in sorted(tm["unreadable_docs"].items())),
                       "no_readable_documents")
    tm["extract_s"] = round(time.time() - t0, 2)
    s = run_rules(c, run_id)
    tm["total_s"] = round(time.time() - t0, 2)
    if tm["ttff_s"] is None:
        tm["ttff_s"] = tm["total_s"]
    tm.update(findings=s["findings"], passes=s["passes"], not_verifiable=s["not_verifiable"],
              rules_crashed=s["crashed"], not_implemented=s["not_implemented"], first_findings=first)
    c.execute("UPDATE run SET finished=?, timings_json=? WHERE id=?",
              (datetime.now().isoformat(timespec="seconds"), json.dumps(tm), run_id))
    c.commit()
    out = Path(out_dir) if out_dir else db_path.parent / "runs" / str(run_id)
    out.mkdir(parents=True, exist_ok=True)
    (out / "timings.json").write_text(json.dumps(tm, indent=1))
    export_jsonl(c, run_id, out / "findings.jsonl")
    c.close()
    return {"run_id": run_id, "db": str(db_path), "out": str(out), **tm}


def _drop_run(c, run_id):
    docs = "SELECT id FROM document WHERE run_id=?"
    for sql in ("DELETE FROM evidence WHERE finding_id IN (SELECT id FROM finding WHERE run_id=?)",
                "DELETE FROM finding WHERE run_id=?", "DELETE FROM rule_stat WHERE run_id=?",
                f"DELETE FROM fact WHERE extract_id IN (SELECT id FROM extract WHERE doc_id IN ({docs}))",
                f"DELETE FROM extract WHERE doc_id IN ({docs})", f"DELETE FROM page WHERE doc_id IN ({docs})",
                "DELETE FROM document WHERE run_id=?", "DELETE FROM run WHERE id=?"):
        c.execute(sql, (run_id,))
    c.commit()


def add_args(p):
    p.add_argument("input", help="folder holding one DPR package")
    p.add_argument("--db", help="SQLite path (default $SAMANVAY_DB or data/samanvay.db)")
    p.add_argument("--out", help="folder for timings.json and findings.jsonl (default <db dir>/runs/<run id>)")
    p.add_argument("--workers", type=int)
    p.add_argument("--project")


def cli(ns):
    try:
        s = run(ns.input, ns.db, ns.out, ns.workers, progress=lambda *a: print(*a, flush=True), project_id=ns.project)
    except BadInput as e:
        print(f"error: {e}. Nothing was checked.", file=sys.stderr)
        return 2
    for rel, why in sorted(s["unreadable_docs"].items()):
        print(f"not read: {rel} ({why})")
    print(f"run={s['run_id']} findings={s['findings']} passes={s['passes']} not_verifiable={s['not_verifiable']} "
          f"crashed_docs={len(s['crashed_docs'])} ttff_s={s['ttff_s']} total_s={s['total_s']} out={s['out']}")
    return 0
