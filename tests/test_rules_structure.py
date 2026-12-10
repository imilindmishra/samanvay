"""T-21 structure rules (C03 C04 C14 C24 C38): planted defects of synth_v1 found, 0 findings on synth_clean."""
import json, unittest
from pathlib import Path

from samanvay import db
from samanvay.extract_all import fixture_db
from samanvay.rules import engine

FIX = Path(__file__).resolve().parent / "fixtures"
MINE = ["C03", "C04", "C14", "C24", "C38"]
EXPECT = {  # planted id -> (rule, outcome key)
    "D07": ("C03", "structure_missing:BOX@26150"), "D08": ("C03", "structure_missing:MNB@35050"),
    "D09": ("C03", "structure_missing:PUP@30820"), "D10": ("C04", "span_arrangement:MNB@21640"),
    "D11": ("C04", "structure_width:MNB@33410"), "D13": ("C24", "duplicate:BOX@18420"),
    "D14": ("C38", "culvert_class:BOX@22700"), "D16": ("C14", "vertical_clearance:VUP@27900"),
    "D17": ("C14", "vertical_clearance:LVUP@36240:horizontal"),
}
NOT_HERE = {  # planted id -> why these rules do not catch it
    "D12": "P&P span callout is single-token until the T-16 reader verifies it",
    "D15": "main-report structure counts are not extracted",
    "D32": "duplicate BOQ item (C24-BOQ)",
    "D20": "GAD (C04-GAD)", "D21": "GAD (C04-GAD)", "D22": "GAD (C04-GAD)",
    "D23": "GAD (C30-GAD)", "D24": "GAD (C30-GAD)",
}


def run(name, only=MINE):
    src, run_id = fixture_db(name)
    c = db.connect(":memory:")
    src.backup(c)          # keep the shared fixture DB free of rule output
    engine.run_rules(c, run_id, only=only)
    return c, run_id


def outcomes(c, run_id, status):
    return {(r["rule_id"], r["fingerprint"].split("|")[1]): r for r in c.execute(
        "SELECT * FROM finding WHERE run_id=? AND status=?", (run_id, status))}


class SynthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.run_id = run("synth_v1")
        cls.found = outcomes(cls.c, cls.run_id, "FINDING")

    def test_planted_accounted_for(self):
        planted = {d["id"] for d in json.loads((FIX / "synth_v1" / "planted.json").read_text())
                   if d["expected_rule"] in MINE}
        self.assertEqual(planted, set(EXPECT) | set(NOT_HERE))

    def test_planted_found(self):
        pp_sheets = self.c.execute("SELECT count(*) FROM fact WHERE entity='pp_sheet'").fetchone()[0]
        for pid, key in EXPECT.items():
            if pid == "D09" and not pp_sheets:
                continue   # no plan & profile facts: C03 abstains on the P&P side
            with self.subTest(pid):
                self.assertIn(key, self.found, f"{pid} not found")

    def test_severity(self):
        self.assertEqual(self.found[EXPECT["D07"]]["severity"], "Critical")   # missing from the estimate
        self.assertEqual(self.found[EXPECT["D16"]]["severity"], "Critical")
        self.assertIn("R043", self.found[EXPECT["D16"]]["required_value"])
        self.assertEqual(self.found[EXPECT["D08"]]["severity"], "Major")

    def test_no_crash(self):
        crashed = [r["rule_id"] for r in self.c.execute(
            "SELECT * FROM finding WHERE run_id=? AND reason LIKE 'rule error%'", (self.run_id,))]
        self.assertEqual(crashed, [])

    def test_clean(self):
        c, run_id = run("synth_clean")
        self.assertEqual(sorted(outcomes(c, run_id, "FINDING")), [])


class UnitTest(unittest.TestCase):
    def test_syphon_box_match_and_span(self):
        c = db.connect(":memory:")
        run_id = db.insert_run(c, project_id="t", started="t")
        sb = db.insert_document(c, run_id=run_id, sha256="a", rel_path="b.pdf", role="SCHEDULE_B")
        est = db.insert_document(c, run_id=run_id, sha256="b", rel_path="e.xlsx", role="COST_ESTIMATE")
        for typ, ch, span, fam in (("SYPHON", 1000, "1x2", "bridge"), ("MNB", 2000, "1x20", "bridge")):
            ex = db.insert_extract(c, doc_id=sb)    # one Sch B row = one extract
            for a, v in (("type", typ), ("type_family", fam), ("chainage_m", ch), ("span_arrangement", span)):
                db.insert_fact(c, extract_id=ex, entity="structure", key_chainage_m=ch, key_struct=f"{typ}@{ch}",
                               attribute=a, value=v, source_role="SCHEDULE_B")
        for typ, ch, span in (("BOX", 1010, "1x2"), ("MNB", 2000, "2x10")):
            for a, v in (("type", typ), ("span_arrangement", span)):
                db.add_fact(c, est, "structure", a, v, chainage_m=ch, struct=f"{typ}@{ch}", source_role="COST_ESTIMATE")
        engine.run_rules(c, run_id, only=["C03", "C04"])
        f = outcomes(c, run_id, "FINDING")
        # matched (no C03 miss); Sch B lists the syphon as a bridge, the estimate as a culvert: a type-family finding
        self.assertEqual(sorted(f), [("C04", "span_arrangement:MNB@2000"), ("C04", "structure_type:SYPHON@1000")])
        self.assertEqual(f[("C04", "structure_type:SYPHON@1000")]["severity"], "Minor")
        nv = outcomes(c, run_id, "NOT_VERIFIABLE")
        self.assertIn(("C03", "structure_missing:PLAN_PROFILE"), nv)


if __name__ == "__main__":
    unittest.main()
