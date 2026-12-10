import json, tempfile, unittest
from collections import defaultdict
from pathlib import Path

import openpyxl

from samanvay import db
from samanvay.extract import curves as C

FIX = Path(__file__).resolve().parent / "fixtures"


def run(path):
    c = db.connect()
    did = db.insert_document(c, sha256="-", rel_path="curves.xlsx", role="CURVE_REPORT")
    return c, C.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), str(path))


def grouped(c, entity):
    out = defaultdict(dict)
    for f in db.facts_for(c, entity):
        out[f["key_struct"]][f["attribute"]] = f
    return out


class SynthCurves(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.st = run(FIX / "synth_v1" / "12_curve_report.xlsx")
        cls.truth = json.loads((FIX / "synth_v1" / "truth.json").read_text())["docs"]["12_curve_report.xlsx"]

    def test_horizontal(self):
        self.assertEqual(self.st["h_curves"], len(self.truth["curves"]))
        self.assertEqual(self.st["radius_values"], len(self.truth["curves"]))
        got = grouped(self.c, "curve")
        for t in self.truth["curves"]:
            g = got[f"HC@{round(t['hip_m'])}"]
            self.assertEqual(float(g["radius_m"]["value"]), t["radius_m"])
            self.assertEqual(int(g["start_m"]["value"]), t["start_m"])
            self.assertEqual(int(g["end_m"]["value"]), t["end_m"])
            self.assertEqual(float(g["transition_m"]["value"]), t["Ls_m"])
            self.assertAlmostEqual(float(g["superelevation_pct"]["value"]), t["e_pct"])
            self.assertEqual(float(g["design_speed_kmph"]["value"]), t["speed_kmph"])
            self.assertEqual(g["hand"]["value"], t["hand"])
            self.assertEqual((g["radius_m"]["sheet"], g["radius_m"]["cell"]), ("HCR", f"E{t['row']}"))
            self.assertEqual(g["radius_m"]["source_role"], "CURVE_REPORT")

    def test_vertical(self):
        pvis = self.truth["pvis"]
        self.assertEqual(self.st["pvis"], len(pvis))
        got = grouped(self.c, "vcurve")
        for t in pvis:
            g = got[f"PVI@{t['chainage_m']}"]
            self.assertAlmostEqual(float(g["elevation_m"]["value"]), t["elevation_m"])
            if t["grade_out"] is not None:
                self.assertAlmostEqual(float(g["grade_out_pct"]["value"]), t["grade_out"] * 100, places=6)
            if "K" in t:
                self.assertEqual(float(g["k_value"]["value"]), t["K"])
                self.assertEqual(g["curve_type"]["value"], t["type"])
                self.assertAlmostEqual(float(g["length_m"]["value"]), t["length_m"])
        grades = grouped(self.c, "gradient")
        self.assertEqual(len(grades), len(pvis) - 1)
        steep = max(grades.values(), key=lambda g: abs(float(g["grade_pct"]["value"])))
        self.assertAlmostEqual(float(steep["grade_pct"]["value"]), 3.6, places=6)
        self.assertEqual(int(steep["to_m"]["value"]) - steep["grade_pct"]["key_chainage_m"], 2000)

    def test_hidden_copies_ignored(self):
        self.assertEqual({f["sheet"] for f in db.facts_for(self.c, "curve")}, {"HCR"})
        self.assertEqual(self.st["uncached_used"], 0)


class Abstain(unittest.TestCase):
    def test_uncached_formula_and_units(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Curves"
        ws.append(["Sr. No.", "Start Station", "End Station", "Radius", "Transition Length", "Super Elevation", "Design Speed"])
        ws.append([1, "1+100.00m", "1+300.00m", "450.000m", 40, 0.05, "100 km/h"])
        ws.append([2, "2+100.00m", "2+400.00m", "=900/2", 40, 0.05, "100 km/h"])  # never calculated: no cached value
        hid = wb.create_sheet("Copy")
        hid.append(["Start Station", "Radius"])
        hid.append(["5+000", 99])
        hid.sheet_state = "hidden"
        v = wb.create_sheet("Profile")
        v.append(["PVI Station", "PVI Elevation", "Grade In (%)", "Grade Out (%)"])
        v.append(["0+000", 100, None, 1.5])
        v.append(["1+000", 115, 1.5, -0.5])
        v.append(["2+000", 110, -0.5, None])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.xlsx"
            wb.save(p)
            c, st = run(p)
        self.assertEqual((st["h_curves"], st["radius_values"], st["uncached_abstained"], st["uncached_used"]), (1, 1, 1, 0))
        zero = [f for f in db.facts_for(c) if f["confidence"] == 0]
        self.assertEqual(len(zero), 1)
        self.assertEqual((zero[0]["attribute"], zero[0]["value"], zero[0]["cell"]), ("radius_m", None, "D3"))
        self.assertIn("uncached formula", zero[0]["text"])
        e = db.facts_for(c, "curve", "superelevation_pct")
        self.assertEqual([float(f["value"]) for f in e], [5.0])
        self.assertNotIn("Copy", {f["sheet"] for f in db.facts_for(c)})
        self.assertEqual(sorted(float(f["value"]) for f in db.facts_for(c, "gradient", "grade_pct")), [-0.5, 1.5])

    def test_bad_input(self):
        c, st = run(__file__)
        self.assertEqual(st["not_read"], 1)


if __name__ == "__main__":
    unittest.main()
