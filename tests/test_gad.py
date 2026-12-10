import json, unittest
from pathlib import Path

from samanvay import db
from samanvay.extract import gad
from samanvay.extract.drawing import Line

FIX = Path(__file__).resolve().parent / "fixtures"


def run(pdf, role="GAD"):
    c = db.connect(":memory:")
    doc = c.execute("SELECT * FROM document WHERE id=?",
                    (db.insert_document(c, sha256="-", rel_path=pdf.name, role=role),)).fetchone()
    st = gad.extract(c, doc, str(pdf), ocr=False)
    by_page = {}
    for f in db.facts_for(c, entity="structure"):
        by_page.setdefault(f["page"], {}).setdefault(f["attribute"], []).append(f)
    return st, by_page


def L(text, x0, y0, x1=None, y1=None):
    return Line(text, (x0, y0, x1 if x1 is not None else x0 + 8 * len(text), y1 if y1 is not None else y0 + 10), "ocr")


class SyntheticGad(unittest.TestCase):
    def check(self, name):
        truth = json.loads((FIX / name / "truth.json").read_text())["docs"]["08_gad_structures.pdf"]
        st, pages = run(FIX / name / "08_gad_structures.pdf")
        self.assertEqual(st["gad_sheets"], len(truth["sheets"]))
        self.assertEqual(st["ocr_pages"], 0)
        for s in truth["sheets"]:
            f = pages[s["page"]]
            val = lambda a: f[a][0]["value"]
            ok = lambda a: f[a][0]["agreement"] == 1.0
            with self.subTest(sheet=s["key"]):
                self.assertEqual(val("type"), s["type"])
                self.assertEqual(f["type"][0]["key_struct"], s["key"])
                self.assertEqual(int(val("chainage_m")), s["chainage_m"])
                self.assertEqual(int(val("n_spans")), s["nspans"])
                self.assertAlmostEqual(float(val("span_m")), s["span_m"])
                self.assertAlmostEqual(float(val("overall_length_m")), s["total_length_m"])
                self.assertAlmostEqual(float(val("width_m")), s["width_m"])
                self.assertAlmostEqual(float(val("carriageway_m")), s["carriageway_m"])
                self.assertAlmostEqual(float(val("skew_deg")), s["skew_deg"])
                if s["vertical_clearance_m"] is None:
                    self.assertNotIn("vertical_clearance_m", f)
                else:
                    self.assertAlmostEqual(float(val("vertical_clearance_m")), s["vertical_clearance_m"])
                    self.assertTrue(ok("vertical_clearance_m"))
                for a in ("type", "chainage_m", "span_arrangement", "overall_length_m", "width_m"):
                    self.assertTrue(ok(a), a)
                # skew is printed once only -> not verifiable, with the reason recorded
                self.assertFalse(ok("skew_deg"))
                self.assertIn("skew_deg:single_token", [x["value"] for x in f["not_verifiable"]])
                self.assertTrue(f["span_m"][0]["bbox"])

    def test_synth_v1(self):
        self.check("synth_v1")

    def test_synth_clean(self):
        self.check("synth_clean")

    def test_other_drawings_have_no_gad_sheets(self):
        st, _ = run(FIX / "synth_v1" / "07_plan_profile.pdf", role="PLAN_PROFILE")
        self.assertEqual((st["gad_sheets"], st["pages"]), (0, 6))

    def test_bad_file_not_read(self):
        st, _ = run(FIX / "synth_v1" / "planted.json")
        self.assertEqual(st["not_read"], 1)


class Parsers(unittest.TestCase):
    def test_glued_km_chainage(self):
        self.assertEqual([c.m for c in gad.chainages("ATKm.55+335.00 (RETAINED+NEW)")], [55335])
        self.assertEqual([c.m for c in gad.chainages("AT Ch. Km. 69+936.00")], [69936])

    def test_ocr_title_block(self):
        lines = [L("GENERAL ARRANGEMENT DRAWING", 1400, 1060), L("OF MAJOR BRIDGE", 1440, 1075),
                 L("AT Km.70+980.700 (NEW)", 1430, 1090), L("VSPL/1718/SEC-3/MJB-02(Sht. 1of 2)", 1400, 1120)]
        sh = gad.read_sheet(lines)
        self.assertEqual((sh["type"], sh["chainage_m"]), ("MJB", 70981))
        self.assertTrue(sh["type_ok"])          # title + drawing-number code
        self.assertFalse(sh["ch_ok"])           # one chainage token only
        self.assertNotIn("span", sh)

    def test_support_chain_two_views_agree(self):
        lines = [L("GENERAL ARRANGEMENT DRAWING OF MAJOR BRIDGE AT CH. 81+297.0", 1400, 1060)]
        for y in (60, 700):   # elevation and plan: support labels and the dimension chain between them
            lines += [L("A1", 100, y), L("P1", 400, y), L("P2", 700, y), L("A2", 1000, y),
                      L("45500", 240, y + 20), L("47500", 540, y + 20), L("44800", 840, y + 20)]
        sh = gad.read_sheet(lines)
        terms, _, ok, _ = sh["span"]
        self.assertEqual(gad.arrangement(terms), "1x45.5+1x47.5+1x44.8")
        self.assertTrue(ok)

    def test_title_arrangement_gives_clearance(self):
        lines = [L("GENERAL ARRANGEMENT DRAWING OF", 1400, 1050), L("LIGHT VEHICULAR UNDERPASS", 1400, 1062),
                 L("AT Ch. Km. 69+936.00", 1400, 1074), L("( 1 x 12.0 x 4.5 )", 1400, 1086)]
        sh = gad.read_sheet(lines)
        self.assertEqual(sh["type"], "LVUP")
        self.assertEqual(sh["span"][0], [(1, 12.0)])
        self.assertEqual(sh["vals"]["vertical_clearance_m"][0], 4.5)
        self.assertFalse(sh["span"][2])

    def test_span_length_without_count(self):
        lines = [L("GENERAL ARRANGEMENT DRAWING OF MINOR BRIDGE AT CH. 56+744", 1400, 1060),
                 L("27000c/c OF EXP.JOINT", 300, 90), L("27000c/cOFEXP.JOINT", 300, 500)]
        v, _, ok, _ = gad.read_sheet(lines)["span_m_only"]
        self.assertEqual((v, ok), (27.0, True))

    def test_not_a_gad(self):
        self.assertIsNone(gad.read_sheet([L("PLAN AND PROFILE", 10, 10), L("MINOR BRIDGE", 10, 30)]))


if __name__ == "__main__":
    unittest.main()
