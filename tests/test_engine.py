import csv, tempfile, unittest
from pathlib import Path

import samanvay.db as d
from samanvay import LABEL
from samanvay.rules import engine as E
from samanvay.rules.engine import finding, passed


def clearance_rule(ctx):
    need = ctx.param("min_m") - ctx.params.get("tol_m", 0)
    for f in ctx.require("structure", "vertical_clearance_m"):
        got = ctx.num(f)
        key = f"vertical_clearance_m:{f['key_struct']}"
        if got < need:
            yield finding(f"clearance {got} m below minimum", f"{got} m", f">= {ctx.param('min_m')} m",
                          evidence=[f["id"]], chainage_m=f["key_chainage_m"], key=key)
        else:
            yield passed(key=key, chainage_m=f["key_chainage_m"], evidence=[f["id"]])


def boom(ctx):
    raise RuntimeError("bug")


def bad_finding(ctx):
    yield finding("no values", None, None)


def critical_rule(ctx):
    for f in ctx.facts("structure", "vertical_clearance_m"):
        yield finding("x", "1", "2", evidence=[f["id"]], severity="Critical", key=f"k:{f['id']}")


REG_COLS = ["id", "code", "edition", "clause_table", "parameter", "value", "unit", "applicability", "source_url",
            "source_page", "status", "verified_by", "notes", "signed_off_by", "signed_off_at"]
REG = [
    {"id": "T1", "code": "IRC:SP:84", "edition": "2019", "clause_table": "2.10.2", "value": "5.5", "unit": "m",
     "status": "VERIFIED", "signed_off_by": "agent-verified", "signed_off_at": "2026-12-09T12:00+05:30"},
    {"id": "T2", "code": "IRC:X", "edition": "2000", "clause_table": "1.1", "value": "5.5", "unit": "m",
     "status": "UNVERIFIED"},
]


def rule_toml(rid="T-C14", fn="tests.test_engine:clearance_rule", clause="T1", tol=0, extra=""):
    return f'''[[rule]]
id = "{rid}"
family = "DIMENSION"
title = "test clearance"
fn = "{fn}"
severity = "Critical"
explain = "compare clearance with the minimum"
action = "Provide {{required}} at {{chainage}} (DPR {{observed}}); {{clause}}"
{extra}
[rule.params]
min_m = {{ clause = "{clause}" }}
tol_m = {tol}
'''


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.reg = self.tmp / "reg.csv"
        self.write_reg(REG)
        self.c = d.connect(":memory:")
        self.run = d.insert_run(self.c, project_id="synthetic", started="t")
        doc = d.insert_document(self.c, run_id=self.run, sha256="x", rel_path="schB.pdf", role="SCHEDULE_B")
        gad = d.insert_document(self.c, run_id=self.run, sha256="y", rel_path="gad.pdf", role="GAD")
        self.f1 = d.add_fact(self.c, doc, "structure", "vertical_clearance_m", "5.4", page=3, chainage_m=12450,
                             struct="VUP@12450", unit="m", source_role="SCHEDULE_B")
        self.f2 = d.add_fact(self.c, doc, "structure", "vertical_clearance_m", "5.6", page=3, chainage_m=20100,
                             struct="VUP@20100", unit="m", source_role="SCHEDULE_B")
        self.g1 = d.add_fact(self.c, gad, "gad", "vertical_clearance_m", "5.0", page=1, chainage_m=12450,
                             source_role="GAD")

    def write_reg(self, rows):
        with open(self.reg, "w", newline="") as f:
            w = csv.DictWriter(f, REG_COLS); w.writeheader(); w.writerows(rows)

    def run_toml(self, text, c=None, run=None):
        p = self.tmp / "rules.toml"
        p.write_text(text)
        s = E.run_rules(c or self.c, run or self.run, ruleset=p, register=self.reg)
        rows = (c or self.c).execute("SELECT * FROM finding WHERE run_id=? ORDER BY id", (run or self.run,)).fetchall()
        return s, rows

    def test_threshold_edit_in_toml_flips_result(self):
        _, rows = self.run_toml(rule_toml(tol=0))
        self.assertEqual([r["status"] for r in rows], ["FINDING", "PASS"])
        _, rows = self.run_toml(rule_toml(tol=0.2))
        self.assertEqual([r["status"] for r in rows], ["PASS", "PASS"])

    def test_register_value_drives_threshold(self):
        self.write_reg([dict(REG[0], value="5.0"), REG[1]])
        _, rows = self.run_toml(rule_toml())
        self.assertEqual([r["status"] for r in rows], ["PASS", "PASS"])

    def test_finding_fields_and_label(self):
        s, rows = self.run_toml(rule_toml())
        f = [r for r in rows if r["status"] == "FINDING"][0]
        self.assertEqual(f["observed_value"], "5.4 m")
        self.assertIn(">= 5.5 m", f["required_value"])
        self.assertIn("IRC:SP:84-2019 cl 2.10.2 [T1, VERIFIED, agent-verified]", f["required_value"])
        self.assertIn("12+450", f["action"])
        self.assertIn("IRC:SP:84", f["action"])
        self.assertEqual(f["severity"], "Critical")
        self.assertEqual(f["label"], LABEL)
        self.assertEqual(f["fingerprint"], "T-C14|vertical_clearance_m:VUP@12450|12450")
        ev = self.c.execute("SELECT fact_id FROM evidence WHERE finding_id=?", (f["id"],)).fetchall()
        self.assertEqual([e[0] for e in ev], [self.f1])
        st = self.c.execute("SELECT * FROM rule_stat WHERE rule_id='T-C14'").fetchone()
        self.assertGreater(st["examined"], 0)
        self.assertEqual((st["examined"], st["findings"], st["passes"]), (2, 1, 1))
        self.assertEqual(s["findings"], 1)

    def test_unverified_caps_severity(self):
        _, rows = self.run_toml(rule_toml(clause="T2"))
        f = [r for r in rows if r["status"] == "FINDING"][0]
        self.assertEqual(f["severity"], "Advisory")
        self.assertIn("capped to Advisory", f["reason"])
        self.assertIn("UNVERIFIED", f["required_value"])

    def test_verified_but_not_signed_off_caps(self):
        self.write_reg([dict(REG[0], signed_off_by=""), REG[1]])
        _, rows = self.run_toml(rule_toml())
        self.assertEqual([r["severity"] for r in rows if r["status"] == "FINDING"], ["Advisory"])

    def test_missing_input_not_verifiable(self):
        _, rows = self.run_toml(rule_toml(extra='needs = ["structure.horizontal_clearance_m"]'))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "NOT_VERIFIABLE")
        self.assertIn("missing input: structure.horizontal_clearance_m", rows[0]["reason"])
        self.c.execute("DELETE FROM evidence"); self.c.execute("DELETE FROM finding")
        self.c.execute("DELETE FROM fact")
        _, rows = self.run_toml(rule_toml())
        self.assertEqual([r["status"] for r in rows], ["NOT_VERIFIABLE"])
        self.assertIn("missing input: structure.vertical_clearance_m", rows[0]["reason"])

    def test_missing_register_value_not_verifiable(self):
        self.write_reg([dict(REG[0], value=""), REG[1]])
        _, rows = self.run_toml(rule_toml())
        self.assertEqual(rows[0]["status"], "NOT_VERIFIABLE")
        self.assertIn("no register value", rows[0]["reason"])

    def test_not_implemented_and_crash(self):
        text = rule_toml(rid="A1", fn="samanvay.rules.nonexistent:fn") + rule_toml(rid="A2", fn="tests.test_engine:boom") \
            + rule_toml(rid="A3", fn="tests.test_engine:bad_finding")
        s, rows = self.run_toml(text)
        self.assertEqual(s["not_implemented"], ["A1"])
        self.assertEqual(s["crashed"], 2)
        self.assertTrue(all(r["status"] == "NOT_VERIFIABLE" and "rule error" in r["reason"] for r in rows))

    def test_schedule_d_deviation_suppresses(self):
        doc = d.insert_document(self.c, run_id=self.run, sha256="z", rel_path="schD.pdf", role="SCHEDULE_D")
        dev = d.add_fact(self.c, doc, "deviation", "clearance", "reduced clearance permitted", chainage_m=12500,
                         source_role="SCHEDULE_D")
        _, rows = self.run_toml(rule_toml(extra='deviation_key = "clearance"'))
        self.assertEqual([r["status"] for r in rows], ["PASS", "PASS"])
        r = [r for r in rows if r["key_chainage_m"] == 12450][0]
        self.assertIn("Schedule D", r["reason"])
        ev = [e[0] for e in self.c.execute("SELECT fact_id FROM evidence WHERE finding_id=?", (r["id"],))]
        self.assertIn(dev, ev)

    def test_critical_never_on_drawing_only_evidence(self):
        self.c.execute("DELETE FROM fact WHERE id!=?", (self.g1,))
        self.c.execute("UPDATE fact SET entity='structure' WHERE id=?", (self.g1,))
        _, rows = self.run_toml(rule_toml(fn="tests.test_engine:critical_rule"))
        self.assertEqual(rows[0]["severity"], "Major")
        self.assertIn("drawing-only", rows[0]["reason"])

    def test_deterministic_and_idempotent(self):
        _, a = self.run_toml(rule_toml())
        _, b = self.run_toml(rule_toml())
        key = lambda rows: [(r["status"], r["severity"], r["fingerprint"], r["message"]) for r in rows]
        self.assertEqual(key(a), key(b))
        self.assertEqual(self.c.execute("SELECT count(*) FROM finding").fetchone()[0], 2)
        run2 = d.insert_run(self.c)
        self.assertEqual(self.c.execute("SELECT ruleset_sha FROM run WHERE id=?", (self.run,)).fetchone()[0],
                         E.ruleset_sha(self.tmp / "rules.toml", self.reg))
        self.assertIsNone(self.c.execute("SELECT ruleset_sha FROM run WHERE id=?", (run2,)).fetchone()[0])

    def test_export_jsonl(self):
        self.run_toml(rule_toml())
        out = E.export_jsonl(self.c, self.run)
        f = [o for o in out if o["status"] == "FINDING"][0]
        self.assertEqual((f["family"], f["attribute"], f["struct"]), ("DIMENSION", "vertical_clearance_m", "VUP@12450"))
        self.assertEqual(f["locations"], [{"doc_role": "SCHEDULE_B", "page": 3, "sheet": None, "cell": None, "chainage_m": 12450,
                                           "struct": "VUP@12450"}])

    def test_project_ruleset_loads(self):
        rules, reg = E.load_rules()
        ids = {r["id"] for r in rules}
        for must in ("C01", "C02", "C03", "C04", "C05", "C06", "C07", "C08", "C09", "C10", "C11", "C12", "C14",
                     "C15", "C17", "C18", "C19", "C20", "C21", "C22", "C23", "C24", "C25", "C26", "C27", "C29",
                     "C38", "C40", "C41", "C24-BOQ", "C04-GAD", "C30-GAD"):
            self.assertIn(must, ids)
        for r in rules:
            self.assertTrue(r["fn"].startswith("samanvay.rules.") and ":" in r["fn"], r["id"])
            self.assertTrue(r["explain"] and r["action"], r["id"])
            self.assertTrue(r["clause_ids"] or r["basis"], r["id"])
            for k, v in r["params"].items():
                self.assertIsNotNone(v, f"{r['id']}.{k}")
        c14 = [r for r in rules if r["id"] == "C14"][0]["params"]
        self.assertEqual((c14["vup_vertical_m"], c14["vup_horizontal_m"]), (5.5, 20.0))


if __name__ == "__main__":
    unittest.main()


class ReadableKeyTest(unittest.TestCase):
    def test_readable_key(self):
        from samanvay.rules.engine import readable_key
        self.assertEqual(readable_key("span_arrangement:MNB@21640"), "span arrangement of MNB at 21+640")
        self.assertEqual(readable_key("project_limits:ALIGNMENT_KMZ.length"), "project limits of Alignment KMZ length")
        self.assertEqual(readable_key("gradient"), "gradient")
