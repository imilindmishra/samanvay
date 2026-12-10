import json, subprocess, sys, tempfile, unittest
from pathlib import Path
import openpyxl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "eval"))
import label_kit, freeze_key  # noqa: E402


def rec(**k):
    return json.dumps(k)


class LabelKitTest(unittest.TestCase):
    def test_kit_is_seeded(self):
        with tempfile.TemporaryDirectory() as d:
            s = Path(d, "s"); s.mkdir()
            wb = openpyxl.Workbook(); [wb.create_sheet(f"Bill {i}") for i in range(6)]; wb.save(s / "e.xlsx")
            r1 = label_kit.make_kit(s, 7, Path(d, "o1")); r2 = label_kit.make_kit(s, 7, Path(d, "o2"))
            self.assertEqual(r1["windows"], 10); self.assertEqual(r1["s5_cells"], 300)
            self.assertEqual(Path(d, "o1/S2_windows.json").read_text(), Path(d, "o2/S2_windows.json").read_text())
            self.assertTrue(Path(d, "o1/TAXONOMY.md").exists())

    def test_validate_and_freeze(self):
        with tempfile.TemporaryDirectory() as d:
            k = Path(d, "key.jsonl")
            lines = [rec(key_id="K1", stratum="S1", type="discrepancy", family="STRUCTURE", attribute="span_arrangement",
                         locations=[{"doc_role": "SCHEDULE_B", "page": 3}], values=["2x12", "3x12"], source="blind"),
                     rec(key_id="K2", stratum="S2", type="coverage", unit="W01", checked=True, discrepancies=0),
                     rec(key_id="K3", stratum="S3", type="coverage", unit="design_speed_kmph", checked=True),
                     rec(key_id="K4", stratum="S4", type="coverage", unit="sheet 2", checked=True),
                     rec(key_id="K5", stratum="S5", type="cell", doc_role="SCHEDULE_A", page=4, row_label="1",
                         column="Chainage", value="12+300")]
            k.write_text("\n".join(lines) + "\n")
            r = label_kit.validate(k)
            self.assertEqual((r["strata"], r["errors"], r["cells"]), (5, 0, 1))
            k.write_text(k.read_text() + rec(key_id="K6", stratum="S1", type="discrepancy", family="STRUCTURE",
                                             attribute="not_in_taxonomy", locations=[{"doc_role": "SCHEDULE_B"}]) + "\n")
            self.assertEqual(label_kit.validate(k)["errors"], 1)
            self.assertEqual(freeze_key.main([str(k)]), 0)
            fz = Path(d, "key_freeze.json")
            self.assertEqual(freeze_key.main(["--check", str(fz)]), 0)
            k.write_text(k.read_text() + "\n")
            self.assertEqual(freeze_key.main(["--check", str(fz)]), 1)


if __name__ == "__main__":
    unittest.main()
