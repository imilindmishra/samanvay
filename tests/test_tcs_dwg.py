import json, unittest
from pathlib import Path

from samanvay import db
from samanvay.extract import tcs_dwg as T

FIX = Path(__file__).resolve().parent / "fixtures"
LAYER = {"Bituminous Concrete (BC)": "bc", "Dense Bituminous Macadam (DBM)": "dbm", "Wet Mix Macadam (WMM)": "wmm",
         "Granular Sub-Base (GSB)": "gsb", "Subgrade": "subgrade"}


class SyntheticTcs(unittest.TestCase):
    def check(self, name):
        truth = json.loads((FIX / name / "truth.json").read_text())["docs"]["06_tcs_drawings.pdf"]
        c = db.connect(":memory:")
        doc = c.execute("SELECT * FROM document WHERE id=?",
                        (db.insert_document(c, sha256="-", rel_path="t.pdf", role="TCS_DRAWINGS"),)).fetchone()
        st = T.extract(c, doc, str(FIX / name / "06_tcs_drawings.pdf"))
        self.assertEqual((st["sheets"], st["sheets_with_tcs_id"], st["page_timeouts"]), (truth["pages"], 4, 0))
        got = {}
        for f in db.facts_for(c, entity="tcs_type"):
            got.setdefault(f["key_struct"], {})[f["attribute"]] = f
        ids = {f["page"]: f["value"] for f in db.facts_for(c, entity="tcs_sheet", attribute="tcs_type")}
        self.assertNotIn(1, ids)   # index sheet lists every type -> no id
        for tid, t in truth["types"].items():
            g = got[tid]
            with self.subTest(tcs=tid):
                self.assertEqual(ids[t["page"]], tid)
                for el in ("carriageway", "paved_shoulder", "earthen_shoulder", "median", "service_road", "row"):
                    if t[el]:
                        self.assertAlmostEqual(float(g[f"{el}_m"]["value"]), t[el], msg=el)
                        self.assertEqual(g[f"{el}_m"]["page"], t["page"])
                    else:
                        self.assertNotIn(f"{el}_m", g)
                # both halves of the section print carriageway and paved shoulder -> verified; median only once
                self.assertEqual(g["carriageway_m"]["agreement"], 1.0)
                self.assertEqual(g["paved_shoulder_m"]["agreement"], 1.0)
                self.assertEqual(g["median_m"]["agreement"], 0.0)
                for name_, mm in truth["crust_mm"].items():
                    self.assertAlmostEqual(float(g[f"crust_{LAYER[name_]}_mm"]["value"]), mm)
                self.assertAlmostEqual(float(g["crossfall_pct"]["value"]), 2.5)

    def test_synth_v1(self):
        self.check("synth_v1")

    def test_synth_clean(self):
        self.check("synth_clean")

    def test_dimension_strings(self):
        self.assertEqual([T.dim_value(s) for s in ("7000", "3.500", "2.5 m", "1500 mm", "2.5%", "1:2", "12")],
                         [7.0, 3.5, 2.5, 1.5, None, None, 12.0])
        self.assertEqual(T.layer_of("WET MIX MACADAM"), "wmm")
        self.assertEqual(T.layer_of("REINFORCED WMM"), "wmm")
        self.assertEqual(T.layer_of("DENSE BITUMINOUS MACADAM"), "dbm")


if __name__ == "__main__":
    unittest.main()
