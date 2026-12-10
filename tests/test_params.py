import json, tempfile, unittest, zipfile
from collections import defaultdict
from pathlib import Path

from samanvay import db
from samanvay.extract import params as P

FIX = Path(__file__).resolve().parent / "fixtures"
NS = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
      'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')


def run(path, role):
    c = db.connect()
    did = db.insert_document(c, sha256="-", rel_path=Path(path).name, role=role)
    return c, P.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), str(path))


def values(c):
    out = defaultdict(list)
    for f in db.facts_for(c, "param"):
        out[f["attribute"]].append(float(f["value"]))
    return out


def slide(body):
    return f'<p:sld {NS}><p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>'


def make_pptx(path):
    text = ('<p:sp><p:spPr><a:xfrm><a:off x="127000" y="254000"/><a:ext cx="1270000" cy="635000"/></a:xfrm></p:spPr>'
            '<p:txBody><a:p><a:r><a:t>Upgradation of Existing 2-Lane to 4-Lane</a:t></a:r></a:p>'
            '<a:p><a:r><a:t>Design Speed </a:t></a:r><a:r><a:t>100 km/h; traffic 21,400 PCU/day</a:t></a:r></a:p></p:txBody></p:sp>')
    table = ('<p:graphicFrame><p:xfrm><a:off x="0" y="0"/><a:ext cx="2540000" cy="1270000"/></p:xfrm><a:graphic><a:graphicData>'
             '<a:tbl><a:tr><a:tc><a:txBody><a:p><a:r><a:t>Total Project Cost (A+B):</a:t></a:r></a:p></a:txBody></a:tc>'
             '<a:tc><a:txBody><a:p><a:r><a:t>1234.56</a:t></a:r></a:p></a:txBody></a:tc></a:tr></a:tbl>'
             '</a:graphicData></a:graphic></p:graphicFrame>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ppt/presentation.xml", f'<p:presentation {NS}><p:sldIdLst><p:sldId id="256" r:id="rId2"/>'
                                           f'<p:sldId id="257" r:id="rId1"/></p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="slides/slide1.xml"/><Relationship Id="rId2" Target="slides/slide2.xml"/>'
                   '</Relationships>')
        z.writestr("ppt/slides/slide1.xml", slide(table))   # shown second
        z.writestr("ppt/slides/slide2.xml", slide(text))    # shown first


class Reports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truth = json.loads((FIX / "synth_v1" / "truth.json").read_text())["docs"]

    def test_main_report(self):
        c, st = run(FIX / "synth_v1" / "09_main_report.pdf", "MAIN_REPORT")
        t, v = self.truth["09_main_report.pdf"], values(c)
        for k, attr in (("design_speed_kmph", "design_speed_kmph"), ("carriageway_m", "carriageway_width_m"),
                        ("paved_shoulder_m", "paved_shoulder_m"), ("earthen_shoulder_m", "earthen_shoulder_m"),
                        ("median_m", "median_m"), ("row_m", "row_width_m"), ("design_msa", "design_msa"),
                        ("design_cbr_pct", "design_cbr_pct")):
            self.assertIn(t["params"][k], v[attr], attr)
        self.assertEqual(v["tpc_cr"], [t["cost"]["tpc_cr"]])
        self.assertEqual(v["civil_cost_cr"], [t["cost"]["civil_cost_cr"]])
        self.assertEqual(v["gst_pct"], [t["cost"]["gst_pct"]])
        self.assertEqual(v["project_length_km"], [t["limits"]["length_km"]])
        self.assertEqual(set(v["lanes"]), {4})
        f = db.facts_for(c, "param", "design_speed_kmph")[0]
        self.assertEqual((f["page"], f["source_role"]), (t["params"]["page"], "MAIN_REPORT"))
        x0, y0, x1, y1 = json.loads(f["bbox"])
        self.assertTrue(0 <= x0 < x1 and 0 <= y0 < y1 < 900)
        codes = {(f["key_struct"], f["value"]) for f in db.facts_for(c, "code_ref")}
        self.assertTrue({("IRC:SP:84", "2019"), ("IRC:37", "2018"), ("MORTH", "5")} <= codes)
        self.assertEqual(st["not_read"], 0)

    def test_pavement_report(self):
        c, _ = run(FIX / "synth_v1" / "10_pavement_report.pdf", "PAVEMENT_REPORT")
        t, v = self.truth["10_pavement_report.pdf"], values(c)
        for k in ("design_period_years", "ldf", "vdf", "design_msa"):
            self.assertEqual(v[k], [t["params"][k]], k)
        self.assertEqual(v["growth_rate_pct"], [t["params"]["growth_pct"]])
        self.assertEqual(v["design_cbr_pct"], [t["params"]["design_cbr_pct"], t["params"]["effective_cbr_pct"]])
        crust = t["crust_mm"]
        self.assertEqual(v["crust_bc_mm"], [crust["Bituminous Concrete (BC)"]])
        self.assertEqual(v["crust_dbm_mm"], [crust["Dense Bituminous Macadam (DBM)"]])
        self.assertEqual(v["crust_wmm_mm"], [crust["Wet Mix Macadam (WMM)"]])
        self.assertEqual(v["crust_gsb_mm"], [crust["Granular Sub-Base (GSB)"]])
        self.assertEqual(v["crust_subgrade_mm"], [crust["Subgrade"]])


class Lines(unittest.TestCase):
    def test_patterns(self):
        hit = lambda s: {(a, v) for e, a, v, _, _ in P.match_line(s) if e == "param"}
        self.assertEqual(hit("Total Project Cost (B+C+D+E): Rs. 12,34,56,78,901"), {("tpc_cr", 1234.5679)})
        self.assertEqual(hit("Civil Construction Cost (excl. taxes) Rs. 790.10 Cr."), {("civil_cost_cr", 790.1)})
        self.assertEqual(hit("i GST @ 18% on Civil Cost Rs. 1,51,27,68,217"), {("gst_pct", 18)})
        self.assertEqual(hit("Design Speed 80-100 kmph"), {("design_speed_kmph", 80)})
        self.assertEqual(hit("Table 8-1 MSA Calculation"), set())
        self.assertEqual(hit("lump-sum @ 10% of Total Project Cost (Amount in Crore) | LS | 50.46"), set())
        self.assertEqual(hit("The existing right of way varies between 16 to 40 m"), set())
        self.assertEqual(hit("Four-Lane Carriageway with 7.50 m Slip Roads"), set())
        self.assertEqual(hit("the pavement is 50 msa"), {("design_msa", 50)})
        self.assertEqual(hit("Existing Carriageway | 02 Lane with Paved Shoulder"), set())   # existing road
        self.assertEqual(hit("Upgradation of Existing 2-Lane to 4-Lane"), {("lanes", 4)})


class Pptx(unittest.TestCase):
    def test_slides_tables_order(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            make_pptx(p)
            c, st = run(p, "PATSC_PPT")
        self.assertEqual(st["pages"], 2)
        got = {f["attribute"]: f for f in db.facts_for(c, "param")}
        self.assertEqual((got["lanes"]["value"], got["lanes"]["page"]), ("4", 1))
        self.assertEqual((got["design_speed_kmph"]["value"], got["aadt_pcu"]["value"]), ("100", "21400"))
        self.assertEqual(json.loads(got["design_speed_kmph"]["bbox"]), [10.0, 20.0, 110.0, 70.0])
        self.assertEqual((got["tpc_cr"]["value"], got["tpc_cr"]["page"]), ("1234.56", 2))
        self.assertEqual(got["tpc_cr"]["source_role"], "PATSC_PPT")

    def test_bad_input(self):
        _, st = run(__file__, "MAIN_REPORT")
        self.assertEqual(st["not_read"], 1)


if __name__ == "__main__":
    unittest.main()
