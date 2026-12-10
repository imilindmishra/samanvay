"""T-32: `samanvay run` end to end on the synthetic packages (planted defects found; clean twin has no Major/Critical)."""
import json, tempfile, unittest
from pathlib import Path

from samanvay import cli, db

FIX = Path(__file__).resolve().parent / "fixtures"


def caught(planted, findings):
    """A planted defect is caught by a FINDING of its rule (or a variant like C04-GAD / an allowed co-trigger)
    whose evidence points at the planted document role."""
    rules = [planted["expected_rule"]] + planted.get("may_also_trigger", [])
    return any(f["status"] == "FINDING" and any(f["rule_id"] == r or f["rule_id"].startswith(r + "-") for r in rules)
               and any(l["doc_role"] == planted["role"] for l in f["locations"]) for f in findings)


class CliTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.res = {n: cli.run(FIX / n, db_path=Path(cls.tmp.name) / n / "s.db", workers=2) for n in ("synth_v1", "synth_clean")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def findings(self, n):
        return [json.loads(l) for l in (Path(self.res[n]["out"]) / "findings.jsonl").read_text().splitlines()]

    def test_outputs_and_no_crash(self):
        for n, s in self.res.items():
            self.assertEqual(s["crashed_docs"], [], n)
            self.assertEqual(s["rules_crashed"], 0, n)
            t = json.loads((Path(s["out"]) / "timings.json").read_text())
            self.assertLessEqual(t["ttff_s"], t["total_s"])
            c = db.connect(s["db"])
            self.assertIsNotNone(c.execute("SELECT finished FROM run WHERE id=?", (s["run_id"],)).fetchone()[0])

    def test_table_cells_reach_the_store(self):
        """Cells read in the worker processes are merged into the run's store, for every schedule."""
        c = db.connect(self.res["synth_v1"]["db"])
        roles = {r for (r,) in c.execute("SELECT DISTINCT d.role FROM table_cell t JOIN document d ON d.id=t.doc_id")}
        self.assertTrue({"SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_C", "SCHEDULE_D"} <= roles, roles)

    def test_every_planted_defect_found(self):
        f = self.findings("synth_v1")
        planted = json.loads((FIX / "synth_v1" / "planted.json").read_text())
        missed = [p["id"] + ":" + p["expected_rule"] for p in planted if not caught(p, f)]
        self.assertEqual(missed, [])

    def test_clean_twin_no_major_or_critical(self):
        bad = [(f["rule_id"], f["attribute"], f["struct"]) for f in self.findings("synth_clean")
               if f["status"] == "FINDING" and f["severity"] in ("Major", "Critical")]
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
