"""Shared helper for the schedule-extractor tests: run an extractor on a synthetic fixture."""
import json
from pathlib import Path

from samanvay import db

FIX = Path(__file__).resolve().parent / "fixtures"


def run(module, name, role, pkg="synth_v1"):
    c = db.connect(":memory:")
    doc_id = db.insert_document(c, sha256="-", rel_path=name, role=role)
    doc = c.execute("SELECT * FROM document WHERE id=?", (doc_id,)).fetchone()
    st = module.extract(c, doc, str(FIX / pkg / name))
    return c, st, json.loads((FIX / pkg / "truth.json").read_text())["docs"][name]


def rows(c, entity):
    """{(extract_id): {attribute: value}} grouped per source row, plus page/chainage."""
    out = {}
    for f in db.facts_for(c, entity):
        r = out.setdefault(f["extract_id"], {"_page": f["page"], "_ch": f["key_chainage_m"], "_struct": f["key_struct"]})
        r[f["attribute"]] = f["value"]
    return list(out.values())
