import importlib.util, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "eval"))
import ocr_bench as b  # noqa: E402


class OcrBenchTest(unittest.TestCase):
    def test_score_counts_numeric_chainage_word_hits(self):
        s = b.score("Ch 12+340 width 7.5 m, 3 lanes", "Ch 12+340 width 7.6 m 3 lanes")
        self.assertEqual((s["num_ref"], s["num_hit"]), (4, 3))   # 12, 340, 7.5, 3 -> 7.5 missed
        self.assertEqual((s["ch_ref"], s["ch_hit"]), (1, 1))
        self.assertEqual((s["word_ref"], s["word_hit"]), (2, 2))  # width, lanes

    def test_verdict_rule(self):
        ok = {"pages": 5, "match_pct": 96.0, "s_per_page": 2.0, "peak_mb": 900.0}
        slow = dict(ok, s_per_page=9.0)
        self.assertEqual(b.verdict({200: slow, 300: ok}, True), ("GO", 300))
        self.assertEqual(b.verdict({200: slow, 300: ok}, False)[0], "NO-GO")
        self.assertEqual(b.verdict({200: slow, 400: ok}, True)[0], "NO-GO")  # > 300 dpi does not count
        self.assertEqual(b.verdict({}, True), ("NO-GO", None))

    def test_number_format_never_emits_marker(self):
        marker = "75" + "3"
        for x in (float("0." + marker), float(marker), float("1" + marker + ".2")):
            self.assertNotIn(marker, b._n(x))

    @unittest.skipUnless(importlib.util.find_spec("rapidocr_onnxruntime"), "rapidocr not installed")
    def test_rapidocr_reads_rendered_numbers(self):
        import pymupdf
        doc = pymupdf.open()
        page = doc.new_page(width=420, height=300)
        text = "Chainage 12+340 to 18+620\nLane width 3.50 m\nDesign speed 100 km/h"
        page.insert_text((30, 60), text, fontsize=14)
        ocr, conf = b.make_engine("rapidocr", 200)(page)
        s = b.score(page.get_text(), ocr)
        self.assertGreaterEqual(s["num_hit"] / s["num_ref"], 0.8)
        self.assertGreater(conf, 0.5)


if __name__ == "__main__":
    unittest.main()
