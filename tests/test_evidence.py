import tempfile, unittest
from pathlib import Path
import pymupdf, openpyxl
from samanvay import db, evidence


class EvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        d = pymupdf.open(); p = d.new_page(width=595, height=842)
        p.insert_text((100, 200), "Minor bridge at 12+450, span 2x12 m", fontsize=10)
        d.save(t / "sch_b.pdf")
        wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Bill 2"
        ws["A1"], ws["B1"], ws["C1"], ws["D1"] = "Item", "Qty", "Rate", "Amount"
        ws["A2"], ws["B2"], ws["C2"], ws["D2"] = "Earthwork", 10, 5, "=B2*C2"
        wb.save(t / "est.xlsx")
        c = db.connect(":memory:")
        run = db.insert_run(c)
        d1 = db.insert_document(c, run_id=run, sha256="a", rel_path="sch_b.pdf", role="SCHEDULE_B")
        d2 = db.insert_document(c, run_id=run, sha256="b", rel_path="est.xlsx", role="COST_ESTIMATE")
        cls.f_pdf = db.add_fact(c, d1, "structure", "span_m", 12, page=1, bbox=[98, 188, 300, 204])
        cls.f_xl = db.add_fact(c, d2, "boq_item", "amount", 50, sheet="Bill 2", cell="D2")
        cls.f_none = db.add_fact(c, d1, "param", "x", 1)
        cls.c, cls.dir = c, t

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_crop_size_and_highlight(self):
        r = evidence.render(self.c, self.f_pdf, self.dir, self.dir / "run")
        self.assertEqual(r["kind"], "crop")
        # bbox 202x16 pt + 2x36 pt margin → 274 pt wide, padded to ≥ 360 pt; 150 dpi → 750 px
        self.assertAlmostEqual(r["w"], 750, delta=2)
        self.assertGreaterEqual(r["h"], 120 * 150 // 72 - 1)
        pm = pymupdf.Pixmap(r["path"])
        amber = 0
        for y in range(0, pm.height, 3):
            for x in range(0, pm.width, 3):
                rr, gg, bb = pm.pixel(x, y)[:3]
                amber += rr > 230 and 200 < gg < 245 and bb < 200
        self.assertGreater(amber, 100)
        again = evidence.render(self.c, self.f_pdf, self.dir, self.dir / "run")
        self.assertEqual(again["path"], r["path"])

    def test_cell_card(self):
        r = evidence.render(self.c, self.f_xl, self.dir, self.dir / "run")
        self.assertEqual(r["kind"], "cell")
        self.assertEqual(r["card"]["formula"], "=B2*C2")
        self.assertEqual(r["card"]["row_label"], "Earthwork")
        self.assertEqual(r["card"]["sheet"], "Bill 2")

    def test_no_location(self):
        self.assertEqual(evidence.render(self.c, self.f_none, self.dir, self.dir / "run")["kind"], "none")
        self.assertEqual(evidence.render(self.c, 999, self.dir, self.dir / "run")["reason"], "fact_not_found")


if __name__ == "__main__":
    unittest.main()
