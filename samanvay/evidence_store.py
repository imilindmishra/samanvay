"""Per-finding evidence (T-29/T-31/T-39; pre-rendering for T-54). Builds on evidence.render.

Convention
  run_dir    = <folder of the SQLite file>/runs/<run_id>     (what the web app serves from)
  input_root = folder holding the run's documents at their document.rel_path; the web app renders lazily
               from <run_dir>/input when it exists, otherwise only pre-rendered manifests are shown.
  <run_dir>/evidence/<key>.png         page crops (evidence.render cache, shared between findings)
  <run_dir>/evidence/<finding_id>.json manifest: {"finding_id", "items": [item, ...]} with one item per evidence
      fact, in evidence-row order: n (1-based), fact_id, side, kind (crop|cell|none), png (file name in the
      evidence folder or null), card (cell card dict or null), reason, w, h, doc_role, rel_path, sha256, page,
      sheet, cell, section, value, unit, text, entity, attribute, chainage_m, struct
  Web: GET /api/evidence/<finding_id>/<n>.png (item n) and /api/evidence/<finding_id>.png (first crop).

    python -m samanvay evidence --db DB --run N --input DIR [--run-dir DIR]   → findings=.. crops=.. cells=.. none=..
"""
import json
from pathlib import Path

from samanvay import evidence

_FACTS = ("SELECT ev.fact_id, ev.side, f.entity, f.attribute, f.value, f.unit, f.key_chainage_m AS chainage_m,"
          " f.key_struct AS struct, f.source_role, x.page, x.sheet, x.cell, x.section, x.text, d.role AS doc_role,"
          " d.rel_path, d.sha256 FROM evidence ev JOIN fact f ON f.id=ev.fact_id"
          " LEFT JOIN extract x ON x.id=f.extract_id LEFT JOIN document d ON d.id=x.doc_id"
          " WHERE ev.finding_id=? ORDER BY ev.rowid")


def run_dir_for(db_path, run_id):
    return Path(db_path).resolve().parent / "runs" / str(run_id)


def sources(c, finding_id):
    """Evidence facts of a finding with provenance (no rendering)."""
    out = []
    for n, r in enumerate(c.execute(_FACTS, (finding_id,)).fetchall(), 1):
        d = dict(r)
        src = d.pop("source_role")
        d["doc_role"] = d["doc_role"] or src
        out.append({"n": n, **d})
    return out


def manifest_path(run_dir, finding_id):
    return Path(run_dir) / "evidence" / f"{int(finding_id)}.json"


def load(run_dir, finding_id):
    p = manifest_path(run_dir, finding_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def ensure_evidence(c, finding_id, input_root, run_dir, force=False):
    """Render every evidence fact of the finding (crop or cell card) and write its manifest; returns the manifest."""
    if not force and (m := load(run_dir, finding_id)) is not None:
        return m
    items = []
    for s in sources(c, finding_id):
        r = evidence.render(c, s["fact_id"], input_root, run_dir)
        items.append({**s, "kind": r["kind"], "png": Path(r["path"]).name if r["kind"] == "crop" else None,
                      "card": r.get("card"), "reason": r.get("reason"), "w": r.get("w"), "h": r.get("h")})
    m = {"finding_id": int(finding_id), "items": items}
    p = manifest_path(run_dir, finding_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    return m


def png_path(run_dir, item):
    return Path(run_dir) / "evidence" / Path(item["png"]).name if item and item.get("png") else None  # never outside evidence/


def prerender(c, run_id, input_root, run_dir, force=False):
    """Manifests for every FINDING / NOT_VERIFIABLE of a run; returns counts."""
    n = {"findings": 0, "crops": 0, "cells": 0, "none": 0}
    for (fid,) in c.execute("SELECT id FROM finding WHERE run_id=? AND status!='PASS' ORDER BY id", (run_id,)).fetchall():
        n["findings"] += 1
        for it in ensure_evidence(c, fid, input_root, run_dir, force)["items"]:
            n[{"crop": "crops", "cell": "cells"}.get(it["kind"], "none")] += 1
    return n


def add_args(p):
    p.add_argument("--db", required=True)
    p.add_argument("--run", type=int, required=True)
    p.add_argument("--input", required=True, help="folder with the run's documents (document.rel_path is relative to it)")
    p.add_argument("--run-dir", help="default: <db folder>/runs/<run>")
    p.add_argument("--force", action="store_true")


def cli(ns):
    from samanvay import db
    n = prerender(db.connect(ns.db), ns.run, ns.input, ns.run_dir or run_dir_for(ns.db, ns.run), ns.force)
    print(" ".join(f"{k}={v}" for k, v in n.items()))
    return 0
