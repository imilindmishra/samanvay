import tempfile, unittest, zipfile
from pathlib import Path
import pymupdf, openpyxl
from samanvay import ingest, db


def pdf(path, text, w=595, h=842, pages=1):
    d = pymupdf.open()
    for _ in range(pages):
        p = d.new_page(width=w, height=h)
        p.insert_textbox(pymupdf.Rect(30, 30, w - 30, h - 30), text, fontsize=9)
    d.save(path)


class IngestTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        body = " lorem ipsum" * 30
        pdf(t / "a.pdf", "National Highways Authority SCHEDULE - A (See Clause 10.1) Site of the Project" + body)
        pdf(t / "b.pdf", "SCHEDULE – B (See Clause 2.1) Development of the Project Highway" + body)
        pdf(t / "c.pdf", "Schedule-C (Project Facilities)" + body)
        pdf(t / "d.pdf", "SCHEDULE - D (See Clause 2.1) Specifications and Standards" + body)
        pdf(t / "x1.pdf", "TYPICAL CROSS SECTION TCS-1 MEDIAN CAMBER 2.5% TCS-2" + body, w=1191, h=842)
        pdf(t / "x2.pdf", "PLAN AND PROFILE HIP Design Speed (V) = 100 km/h Lc = 300" + body, w=1191, h=842)
        pdf(t / "x3.pdf", "GENERAL ARRANGEMENT OF MINOR BRIDGE span arrangement 2x12" + body, w=1191, h=842)
        pdf(t / "r.pdf", "Pavement Design Report subgrade CBR MSA design of flexible pavement" + body)
        pdf(t / "tr.pdf", "Traffic Survey Report traffic volume count axle load" + body)
        wb = openpyxl.Workbook(); wb.active.title = "RECAP"; wb.create_sheet("Abs-MCW"); wb.save(t / "est.xlsx")
        wb = openpyxl.Workbook(); wb.active.title = "HCR"; wb.create_sheet("VCR"); wb.save(t / "cur.xlsx")
        with zipfile.ZipFile(t / "al.kmz", "w") as z:
            z.writestr("doc.kml", "<kml/>")
        (t / "notes.txt").write_text("x")
        cls.dir = t

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_roles(self):
        exp = {"a.pdf": "SCHEDULE_A", "b.pdf": "SCHEDULE_B", "c.pdf": "SCHEDULE_C", "d.pdf": "SCHEDULE_D",
               "x1.pdf": "TCS_DRAWINGS", "x2.pdf": "PLAN_PROFILE", "x3.pdf": "GAD", "r.pdf": "PAVEMENT_REPORT",
               "tr.pdf": "TRAFFIC_REPORT", "est.xlsx": "COST_ESTIMATE", "cur.xlsx": "CURVE_REPORT",
               "al.kmz": "ALIGNMENT_KMZ", "notes.txt": "UNKNOWN"}
        for name, role in exp.items():
            with self.subTest(name=name):
                self.assertEqual(ingest.detect(self.dir / name)["role"], role)

    def test_name_is_weak_prior(self):
        # content says Schedule B, the misleading name says schedule A → content wins
        p = self.dir / "schedule A copy.pdf"
        p.write_bytes((self.dir / "b.pdf").read_bytes())
        self.assertEqual(ingest.detect(p)["role"], "SCHEDULE_B")
        p.unlink()

    def test_page_kinds(self):
        self.assertEqual(ingest.page_kind(500, 0.0), "text")
        self.assertEqual(ingest.page_kind(10, 0.9), "raster")
        self.assertEqual(ingest.page_kind(10, 0.0), "vector-no-text")
        self.assertEqual(ingest.page_kind(40, 0.0, drawings=3), "title")            # cover sheet: read
        self.assertEqual(ingest.page_kind(40, 0.0, drawings=900), "vector-no-text")  # drawing without text
        self.assertEqual(ingest.page_kind(3, 0.0, drawings=3), "vector-no-text")
        self.assertEqual(ingest.page_kind(500, 0.9), "mixed")

    def test_ingest_store(self):
        c = db.connect(":memory:")
        docs = ingest.ingest(c, self.dir)
        self.assertEqual(len(docs), 13)
        n = c.execute("select count(*) from page").fetchone()[0]
        self.assertGreaterEqual(n, 9)
        self.assertEqual(c.execute("select count(distinct sha256) from document").fetchone()[0], 13)


if __name__ == "__main__":
    unittest.main()


class CombinedSchedulesTest(unittest.TestCase):
    def test_sections(self):
        heads = ["Schedules", "SCHEDULE - A\n(See Clause 2.1)", "(Schedule-A)\nAnnex II", "Schedule - B",
                 "body\n" * 12 + "Schedule D", "(Schedule B-1)", "Schedule-C", "SCHEDULE -D", "Schedule - E"]  # base-14 font: ASCII dashes
        with tempfile.TemporaryDirectory() as t:
            d = pymupdf.open()
            for h in heads:
                d.new_page().insert_text((40, 60), h + "\nlorem ipsum", fontsize=9)
            d.save(Path(t) / "s.pdf")
            info = ingest.detect(Path(t) / "s.pdf")
            self.assertEqual(info["role"], "SCHEDULE_A")   # cover page first: the headings decide
            self.assertEqual(info["sections"], {"SCHEDULE_A": [1, 2], "SCHEDULE_B": [3, 4, 5],
                                                "SCHEDULE_C": [6], "SCHEDULE_D": [7]})
            self.assertEqual([p["role"] for p in info["pages"]][-2:], ["SCHEDULE_D", None])
