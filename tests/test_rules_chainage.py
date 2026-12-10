"""T-20 chainage rules (C01 C02 C05 C23): planted defects of synth_v1 found, 0 findings on synth_clean."""
import json, unittest
from pathlib import Path

from samanvay import db
from samanvay.rules import engine
from tests.test_rules_structure import outcomes, run

FIX = Path(__file__).resolve().parent / "fixtures"
MINE = ["C01", "C02", "C05", "C23"]
EXPECT = {  # planted id -> (rule, outcome key)
    "D01": ("C01", "project_limits:MAIN_REPORT.length"),
    "D02": ("C02", "tcs_coverage:TCS_SCHEDULE.gap@16210"),
    "D03": ("C02", "tcs_coverage:TCS_SCHEDULE.overlap@20950"),
    "D04": ("C02", "tcs_coverage:TCS_SCHEDULE.row@18810"),
    "D05": ("C05", "schedule_total:SCHEDULE_B.service_road#1"),
    "D06": ("C23", "chainage_format:SCHEDULE_B.service_road@21000"),
}


class SynthTest(unittest.TestCase):
    def test_planted_found(self):
        planted = {d["id"] for d in json.loads((FIX / "synth_v1" / "planted.json").read_text())
                   if d["expected_rule"] in MINE}
        self.assertEqual(planted, set(EXPECT))
        c, run_id = run("synth_v1", MINE)
        found = outcomes(c, run_id, "FINDING")
        for pid, key in EXPECT.items():
            with self.subTest(pid):
                self.assertIn(key, found)
        self.assertEqual(c.execute("SELECT count(*) FROM finding WHERE run_id=? AND reason LIKE 'rule error%'",
                                   (run_id,)).fetchone()[0], 0)

    def test_clean(self):
        c, run_id = run("synth_clean", MINE)
        self.assertEqual(sorted(outcomes(c, run_id, "FINDING")), [])


class CountTest(unittest.TestCase):
    """C05 summary counts: generic CULVERT rows are compared with the summed culvert kinds."""

    def _db(self, stated_box):
        c = db.connect(":memory:")
        run_id = db.insert_run(c, project_id="t", started="t")
        doc = db.insert_document(c, run_id=run_id, sha256="a", rel_path="b.pdf", role="SCHEDULE_B")
        for typ, ch in (("BOX", 1000), ("CULVERT", 2000), ("CULVERT", 3000), ("PIPE", 4000), ("MNB", 5000)):
            db.add_fact(c, doc, "structure", "type", typ, chainage_m=ch, struct=f"{typ}@{ch}", source_role="SCHEDULE_B")
        for typ, n in (("BOX", stated_box), ("PIPE", 1), ("MNB", 1)):
            db.add_fact(c, doc, "structure_count", "stated_count", n, struct=typ, source_role="SCHEDULE_B")
        engine.run_rules(c, run_id, only=["C05"])
        return outcomes(c, run_id, "FINDING")

    def test_generic_culverts(self):
        self.assertEqual(self._db(3), {})
        self.assertEqual(sorted(self._db(5)), [("C05", "schedule_total:SCHEDULE_B.count.culverts")])


if __name__ == "__main__":
    unittest.main()
