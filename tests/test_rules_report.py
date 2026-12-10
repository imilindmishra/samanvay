"""C03-RPT: main-report structure summary counts vs Schedule B (planted D15)."""
import unittest

from samanvay.extract.report_counts import table_rows
from samanvay.extract_all import fixture_db
from samanvay.rules.engine import run_rules


class ReportCountsTest(unittest.TestCase):
    def test_table_rows(self):
        lines = ["5. STRUCTURES", "Type of Structure", "Nos.", "Major Bridge", "1", "Minor Bridge 4", "Box Culvert",
                 "10", "Pipe Culvert", "6", "6. COST"]
        self.assertEqual([(k, n) for k, n, _ in table_rows(lines)], [("MJB", 1), ("MNB", 4), ("BOX", 10), ("PIPE", 6)])
        # prose mentions are not a table
        self.assertEqual(table_rows(["The minor bridge at 12 is retained.", "Box culvert", "3"]), [])

    def test_planted_and_clean(self):
        c, r = fixture_db("synth_v1")
        run_rules(c, r, only=["C03-RPT"])
        msgs = [m for (m,) in c.execute("SELECT message FROM finding WHERE rule_id='C03-RPT' AND status='FINDING'")]
        self.assertTrue(any("4 minor bridges" in m and "lists 3" in m for m in msgs), msgs)
        c, r = fixture_db("synth_clean")
        s = run_rules(c, r, only=["C03-RPT"])
        self.assertEqual((s["findings"], s["crashed"]), (0, 0))
        self.assertGreater(s["passes"], 0)


if __name__ == "__main__":
    unittest.main()
