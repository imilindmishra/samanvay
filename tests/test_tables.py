import tempfile, unittest
from pathlib import Path
import pymupdf
from samanvay import tables as T

HEAD = ["Sl. No.", "Chainage (km)", "Type of Structure", "Span (m)"]


def draw_table(page, x0, y0, rows, colw=110, rowh=18):
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            r = pymupdf.Rect(x0 + j * colw, y0 + i * rowh, x0 + (j + 1) * colw, y0 + (i + 1) * rowh)
            page.draw_rect(r, color=(0, 0, 0), width=0.6)
            page.insert_text((r.x0 + 3, r.y1 - 5), v, fontsize=8)
    return y0 + len(rows) * rowh


def make_pdf(path):
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((40, 40), "SCHEDULE - B (synthetic)", fontsize=12)
    rows1 = [HEAD] + [[str(i), f"{10 + i}+{i * 37 % 1000:03d}", "Box culvert", f"{i}x3"] for i in range(1, 40)]
    draw_table(p1, 40, 60, rows1)
    p2 = doc.new_page(width=595, height=842)
    rows2 = [HEAD] + [[str(i), f"{10 + i}+{i * 37 % 1000:03d}", "Minor bridge", "2x12"] for i in range(40, 52)]
    draw_table(p2, 40, 40, rows2)
    doc.save(path)


class TablesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pdf = str(Path(cls.tmp.name, "t.pdf"))
        make_pdf(cls.pdf)
        cls.tables, cls.stats = T.extract_tables(cls.pdf)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_stitched_with_header(self):
        self.assertEqual(self.stats["tables"], 2)
        self.assertEqual(len(self.tables), 1)
        t = self.tables[0]
        self.assertEqual(t.header, HEAD)
        self.assertEqual(len(t.body), 51)
        self.assertEqual(t.body[-1][0], "51")
        self.assertEqual(t.row_page(50)[0], 2)
        self.assertEqual(t.row_page(0)[0], 1)

    def test_agreement_is_one_on_synth(self):
        self.assertEqual(self.tables[0].agreement, 1.0)
        self.assertEqual(self.stats["cells_compared"], self.stats["cells_equal"])

    def test_records(self):
        rec = self.tables[0].records()[0]
        self.assertEqual(rec["Chainage (km)"], "11+037")

    def test_header_merge(self):
        hdr = T.merge_header([["Chainage", None, "Span"], ["From", "To", "(m)"]])
        self.assertEqual(hdr, ["Chainage From", "Chainage To", "Span (m)"])

    def test_header_detection(self):
        self.assertTrue(T.is_header_row(["Sl", "Chainage", "Type", "12"]))
        self.assertFalse(T.is_header_row(["1", "12+300", "Box", "3.5"]))

    def test_bad_file_never_raises(self):
        bad = Path(self.tmp.name, "bad.pdf"); bad.write_bytes(b"not a pdf")
        tabs, st = T.extract_tables(str(bad))
        self.assertEqual(tabs, [])
        self.assertEqual(st["errors"], 1)

    def test_second_opinion_off(self):
        tabs, st = T.extract_tables(self.pdf, second_opinion=False)
        self.assertIsNone(tabs[0].agreement)
        self.assertEqual(tabs[0].reason, "second_opinion_unavailable")

    def test_hard_cap(self):
        import time
        with self.assertRaises(T.PageTimeout):
            T._forked(lambda: time.sleep(5), 0.2)
        self.assertEqual(T._forked(lambda: [1, 2], 2), [1, 2])
        tabs, st = T.extract_tables(self.pdf, hard_cap=True)
        self.assertEqual(len(tabs), 1)

    def test_time_cap(self):
        import time
        with self.assertRaises(T.PageTimeout):
            with T.time_cap(0.05):
                time.sleep(0.5)


if __name__ == "__main__":
    unittest.main()
