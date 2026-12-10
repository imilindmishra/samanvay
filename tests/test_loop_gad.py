"""GAD OCR is bounded by a page count, not a clock: the OCR'd pages and the facts depend only on the document."""
import itertools, tempfile, unittest
from pathlib import Path
from unittest import mock

import pymupdf

from samanvay import db
from samanvay.extract import drawing as D, gad
from tests._rulefix import Pkg, keys, run as run_rules

TITLE = "GENERAL ARRANGEMENT DRAWING OF MINOR BRIDGE AT CH. 12+345"


class FakeEngine:
    """Stands in for RapidOCR: one title box per tile, and it records how many tiles it was asked to read."""
    def __init__(self):
        self.calls = 0

    def __call__(self, img):
        self.calls += 1
        return [([[10, 10], [400, 10], [400, 30], [10, 30]], TITLE, 0.9)], None


def outlined_pdf(n, gad_text_page=None):
    """n wide sheets with no GAD title in the text layer (outlined CAD text -> OCR candidates)."""
    p = Path(tempfile.mkdtemp()) / "gad.pdf"
    doc = pymupdf.open()
    for i in range(n):
        pg = doc.new_page(width=1684, height=1191)
        pg.insert_text((100, 100), TITLE if i == gad_text_page else f"SHEET {i + 1}")
    doc.save(p)
    doc.close()
    return p


def run(pdf, clock_step, **kw):
    """Extract with a mocked wall clock advancing clock_step seconds per read; returns (stats, OCR'd pages, facts)."""
    c = db.connect(":memory:")
    doc = c.execute("SELECT * FROM document WHERE id=?",
                    (db.insert_document(c, sha256="-", rel_path="gad.pdf", role="GAD"),)).fetchone()
    eng, seen, real = FakeEngine(), [], D.ocr_lines
    tick = itertools.count(0, clock_step)

    def spy(page, **k):
        seen.append(page.number)
        return real(page, **k)
    with mock.patch.object(D, "ocr_engine", return_value=eng), mock.patch.object(D, "ocr_lines", spy), \
            mock.patch("time.monotonic", lambda: float(next(tick))), mock.patch("time.time", lambda: float(next(tick))):
        st = gad.extract(c, doc, str(pdf), **kw)
    facts = [tuple(f[k] for k in ("page", "attribute", "value", "agreement")) for f in db.facts_for(c)]
    return st, seen, eng.calls, facts


class PageBudget(unittest.TestCase):
    def test_same_pages_and_facts_under_slow_and_fast_clock(self):
        pdf = outlined_pdf(gad.OCR_MAX_PAGES + 3)
        fast, slow = run(pdf, 0), run(pdf, 1000)      # 1000 s per clock read would exhaust any time budget
        self.assertEqual(fast[1], list(range(gad.OCR_MAX_PAGES)))  # first OCR_MAX_PAGES outlined pages, in page order
        self.assertEqual(fast, slow)                    # stats, OCR'd pages, tiles read, facts: identical
        self.assertEqual(slow[2], gad.OCR_MAX_PAGES * 9)                # every tile of every budgeted page (no per-page clock cap)
        st = slow[0]
        self.assertEqual((st["ocr_pages"], st["ocr_skipped"], st["ocr_skip_reason"]), (gad.OCR_MAX_PAGES, 3, "page budget"))
        self.assertTrue(slow[3])                        # the OCR'd title gives GAD facts
        cov = [f for f in slow[3] if f[1] == "ocr_skipped"]
        self.assertEqual([f[0] for f in cov], [gad.OCR_MAX_PAGES + k for k in (1, 2, 3)])  # one coverage fact per unread page (1-based)
        self.assertEqual({f[2] for f in cov}, {"page budget"})

    def test_text_layer_gad_pages_do_not_use_the_budget(self):
        # control: a sheet with a GAD title in its text layer is never OCR'd and never counted as skipped
        n = gad.OCR_MAX_PAGES
        st, seen, _, facts = run(outlined_pdf(n + 1, gad_text_page=0), 1000)
        self.assertEqual(seen, list(range(1, n + 1)))
        self.assertEqual((st["ocr_pages"], st["ocr_skipped"]), (n, 0))
        self.assertNotIn("ocr_skip_reason", st)
        self.assertFalse([f for f in facts if f[1] == "ocr_skipped"])

    def test_page_subset_order_does_not_matter(self):
        pdf = outlined_pdf(5)
        a, b = run(pdf, 0, pages=[4, 1, 3, 0], ocr_max_pages=2), run(pdf, 1000, pages=[0, 1, 3, 4], ocr_max_pages=2)
        self.assertEqual(a, b)
        self.assertEqual(a[1], [0, 1])

    def test_no_budget_reads_every_outlined_page(self):
        st, seen, _, _ = run(outlined_pdf(6), 1000, ocr_max_pages=None)
        self.assertEqual((len(seen), st["ocr_skipped"]), (6, 0))

    def test_unread_for_any_reason_is_recorded(self):
        """Engine missing, an OCR error or OCR off: every outlined page is recorded as not OCR'd, with the reason."""
        def facts_for(**kw):
            c = db.connect(":memory:")
            doc = c.execute("SELECT * FROM document WHERE id=?",
                            (db.insert_document(c, sha256="-", rel_path="gad.pdf", role="GAD"),)).fetchone()
            st = gad.extract(c, doc, str(outlined_pdf(3)), **kw)
            return st, sorted((f["page"], f["value"]) for f in db.facts_for(c, "gad_coverage", "ocr_skipped"))
        with mock.patch.object(D, "ocr_engine", return_value=None):
            st, f = facts_for()
        self.assertEqual((st["ocr_skipped"], f), (3, [(1, "OCR not available"), (2, "OCR not available"),
                                                       (3, "OCR not available")]))
        with mock.patch.object(D, "ocr_lines", side_effect=RuntimeError("tile")):
            self.assertEqual(facts_for()[1][0], (1, "OCR not available"))
        self.assertEqual(facts_for(ocr=False)[1], [(1, "OCR off"), (2, "OCR off"), (3, "OCR off")])



def presence(skipped_pages):
    """Schedule B VUP with no GAD near it; the GAD volume has another VUP far away (same family, so 'no GAD' applies)."""
    p = Pkg()
    for role, ch in (("SCHEDULE_B", 12450), ("GAD", 20000)):
        for a, v in (("type", "VUP"), ("type_family", "underpass"), ("chainage_m", ch)):
            p.fact(role, "structure", a, v, chainage_m=ch, struct=f"VUP@{ch}")
    for pg in skipped_pages:
        p.fact("GAD", "gad_coverage", "ocr_skipped", "page budget", page=pg)
    return run_rules(p.c, p.run, "C03-GAD")


class PresenceWithUnreadPages(unittest.TestCase):
    def test_unread_gad_pages_make_missing_gad_not_verifiable(self):
        out = presence([7, 9])
        self.assertNotIn("structure_missing:VUP@12450", keys(out))
        nv = [r for r in out["NOT_VERIFIABLE"] if "structure_missing:VUP@12450" in r["fingerprint"]]
        self.assertEqual(len(nv), 1)
        msg = nv[0]["message"]   # the engine spells 'GAD' out as 'GAD drawings' in messages
        for part in ("2 outlined GAD", "pages were not OCR'd (page budget)", "may be among them"):
            self.assertIn(part, msg)

    def test_all_pages_read_still_finding(self):
        out = presence([])
        self.assertIn("structure_missing:VUP@12450", keys(out))
        self.assertIn("structure_missing:VUP@20000", keys(out))   # the extra GAD is unaffected


if __name__ == "__main__":
    unittest.main()
