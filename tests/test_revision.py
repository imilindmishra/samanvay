"""T-47: findings of R1 (synth_v1) vs R2 = the corrected package (synth_clean), and vs R2 missing a document."""
import shutil, tempfile, unittest
from pathlib import Path

from samanvay import cli, db, revision

FIX = Path(__file__).resolve().parent / "fixtures"


class RevisionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        partial = cls.tmp / "r2_partial"
        shutil.copytree(FIX / "synth_v1", partial)
        (partial / "11_cost_estimate.xlsx").unlink()   # R2 re-submitted without the estimate
        cls.dbp = cls.tmp / "s.db"
        cls.r1 = cli.run(FIX / "synth_v1", cls.dbp, cls.tmp / "o1", project_id="p")["run_id"]
        cls.r2 = cli.run(FIX / "synth_clean", cls.dbp, cls.tmp / "o2", project_id="p")["run_id"]
        cls.r3 = cli.run(partial, cls.dbp, cls.tmp / "o3", project_id="p")["run_id"]
        cls.c = db.connect(str(cls.dbp))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_identity_drops_chainage_and_suffix(self):
        self.assertEqual(revision.identity("C04|span_arrangement:MNB@12180|12180#2"), "C04|span_arrangement:MNB@12180")

    def test_corrected_package_resolves(self):
        d = revision.diff(self.c, self.r1, self.r2)
        n = d["counts"]
        self.assertGreater(n["resolved"], 20)
        self.assertEqual(n["still_open"] + n["new"], len(revision._findings(self.c, self.r2)))
        self.assertEqual(sum(n[s] for s in ("still_open", "resolved", "not_rechecked")), len(revision._findings(self.c, self.r1)))

    def test_same_package_all_still_open(self):
        d = revision.diff(self.c, self.r1, self.r1)
        self.assertEqual(d["counts"]["resolved"] + d["counts"]["new"] + d["counts"]["not_rechecked"], 0)

    def test_missing_document_not_rechecked(self):
        d = revision.diff(self.c, self.r1, self.r3)
        nr = d["not_rechecked"]
        self.assertTrue(nr)
        self.assertTrue(all("COST_ESTIMATE" in x["missing_roles"] or not x["missing_roles"] for x in nr))
        self.assertFalse([x for x in d["resolved"] if x["old"]["rule_id"] in ("C06", "C24-BOQ")])


if __name__ == "__main__":
    unittest.main()
