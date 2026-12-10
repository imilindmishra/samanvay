"""A reviewed-run fixture on synth_v1 for the T-29/T-31/T-39 tests: real ingest of the synthetic package plus a few
hand-made findings whose evidence facts point at real text (PDF bbox) and real cells (XLSX), until the pipeline runs.
"""
from pathlib import Path

import pymupdf

from samanvay import db, ingest

SYNTH = Path(__file__).parent / "fixtures" / "synth_v1"


def build(c, project_id=None):
    run = db.insert_run(c, project_id=project_id)
    docs = {p.name: (doc_id, role) for doc_id, p, role in ingest.ingest(c, SYNTH, run)}

    def pdf_fact(name, page, needle, entity, attr, value, unit=None, ch=None):
        doc = pymupdf.open(SYNTH / name)
        rect = doc[page - 1].search_for(needle)[0]
        doc.close()
        return db.add_fact(c, docs[name][0], entity, attr, value, page=page, bbox=list(rect), text=needle, unit=unit,
                           chainage_m=ch, source_role=docs[name][1], extractor="test")

    def xl_fact(name, sheet, cell, entity, attr, value, unit=None):
        return db.add_fact(c, docs[name][0], entity, attr, value, sheet=sheet, cell=cell, unit=unit,
                           source_role=docs[name][1], extractor="test")

    end_rep = pdf_fact("09_main_report.pdf", 2, "40+150", "param", "project_end_m", 40150, "m", 40150)
    end_a = pdf_fact("01_schedule_A.pdf", 1, "40+000", "param", "project_end_m", 40000, "m", 40000)
    total_b = pdf_fact("02_schedule_B.pdf", 2, "8500", "service_road", "total_length_m", 8500, "m")
    span_x = xl_fact("11_cost_estimate.xlsx", "Bridge", "G6", "structure", "span_m", 12, "m")
    speed = pdf_fact("09_main_report.pdf", 2, "80 km/h", "param", "design_speed_kmh", 80, "km/h")
    meta = lambda explain, action: {"explain": explain, "action": action, "params": {"chainage_tol_m": 10},
                                    "severity": "Major", "basis": "Internal consistency"}
    db.insert_rule(c, id="C01", family="CHAINAGE", version="1", clause_ids=[], title="Project limits agree",
                   params_json=meta("Start and end chainage are compared across documents.", "Reconcile the limits."))
    db.insert_rule(c, id="C04", family="STRUCTURE", version="1", clause_ids=[], title="Span arrangement agrees",
                   params_json=meta("Spans in the estimate are compared with the GAD.", "Correct the span."))
    db.insert_rule(c, id="C08", family="GEOMETRY", version="1", clause_ids=["R001", "R002"],
                   title="Design speed meets the code", params_json=meta("Design speed vs the ruling value.", "Revise."))
    F = lambda rule, status, sev, msg, ev, **kw: (db.insert_finding(
        c, run_id=run, rule_id=rule, status=status, severity=sev, message=msg, confidence=kw.pop("conf", 0.9), **kw), ev)
    rows = [
        F("C01", "FINDING", "Major", "Project end chainage differs between main report and Schedule A",
          [(end_rep, "a"), (end_a, "b")], observed_value="40+150", required_value="40+000 — Internal consistency",
          action="Reconcile the project limits at 40+150.", key_chainage_m=40150, fingerprint="C01|project_end|40150"),
        F("C04", "FINDING", "Critical", "Span in the cost estimate differs from the GAD", [(span_x, None)],
          observed_value="12 m", required_value="10 m — Internal consistency", action="Correct the span.", conf=0.95),
        F("C01", "FINDING", "Minor", "Service road total exceeds the sum of rows", [(total_b, None)],
          observed_value="8500 m", required_value="8400 m — Internal consistency", action="Correct the total."),
        F("C08", "FINDING", "Advisory", "Design speed below the ruling value", [(speed, None)],
          observed_value="80 km/h", required_value=">= 100 km/h — IRC:SP:84-2019 cl 2.2.1/Table 2.1 [R001]",
          action="List a Schedule D deviation or revise.", conf=0.7),
        F("C04", "NOT_VERIFIABLE", None, "missing input: gad.span_m", [], reason="missing input: gad.span_m"),
        F("C08", "PASS", None, "", []),
    ]
    for fid, ev in rows:
        for fact_id, side in ev:
            db.insert_evidence(c, finding_id=fid, fact_id=fact_id, side=side)
    for rid, ex, nf, np_, nv in (("C01", 3, 2, 0, 0), ("C04", 2, 1, 0, 1), ("C08", 2, 1, 1, 0)):
        c.execute("INSERT INTO rule_stat VALUES (?,?,?,?,?,?)", (run, rid, ex, nf, np_, nv))
    c.commit()
    return {"run": run, "findings": [f for f, _ in rows], "open": [f for f, _ in rows[:4]], "nv": rows[4][0]}
