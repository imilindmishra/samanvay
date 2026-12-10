import json, unittest
from pathlib import Path

from samanvay import db
from samanvay.extract import kmz

FIX = Path(__file__).resolve().parent / "fixtures"


class SyntheticKmz(unittest.TestCase):
    def check(self, name):
        truth = json.loads((FIX / name / "truth.json").read_text())["docs"]
        k, cr = truth["13_alignment.kmz"], truth["12_curve_report.xlsx"]["curves"]
        c = db.connect(":memory:")
        doc = c.execute("SELECT * FROM document WHERE id=?",
                        (db.insert_document(c, sha256="-", rel_path="a.kmz", role="ALIGNMENT_KMZ"),)).fetchone()
        st = kmz.extract(c, doc, str(FIX / name / "13_alignment.kmz"))
        self.assertGreater(st["linestrings"], k["linestrings"])   # centreline + other line placemarks
        self.assertAlmostEqual(st["longest_chain_km"] * 1000, k["centreline_length_m"], delta=k["centreline_length_m"] * 0.002)
        al = {f["attribute"]: f["value"] for f in db.facts_for(c, entity="alignment")}
        self.assertEqual(al["placemark"], k["centreline_placemark"])   # not the PROW boundary
        self.assertAlmostEqual(float(al["max_gap_m"]), k["gap_m"], delta=2)
        self.assertAlmostEqual(int(al["start_m"]), k["chainage_points"][0], delta=20)   # fitted to label points
        curves = {}
        for f in db.facts_for(c, entity="curve"):
            curves.setdefault(f["key_struct"], {})[f["attribute"]] = f
        self.assertEqual(len(curves), len(cr))
        for t in cr:   # each report curve has a KMZ curve within 50 m of its HIP, radius within 2 %
            got = min(curves.values(), key=lambda g: abs(g["radius_m"]["key_chainage_m"] - t["hip_m"]))
            with self.subTest(hip=t["hip_m"]):
                self.assertLess(abs(got["radius_m"]["key_chainage_m"] - t["hip_m"]), 50)
                self.assertAlmostEqual(float(got["radius_m"]["value"]), t["radius_m"], delta=t["radius_m"] * 0.02)

    def test_synth_v1(self):
        self.check("synth_v1")

    def test_synth_clean(self):
        self.check("synth_clean")

    def test_circumradius(self):
        import math
        pts = [(100 * math.cos(a), 100 * math.sin(a)) for a in (0.1, 0.4, 0.7)]
        self.assertAlmostEqual(kmz.circumradius(*pts), 100, places=6)
        self.assertEqual(kmz.circumradius((0, 0), (1, 0), (2, 0)), float("inf"))


if __name__ == "__main__":
    unittest.main()
