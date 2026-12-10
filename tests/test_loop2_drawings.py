"""Loop 2 (builder D): TCS variant sheet ids, second readings by mirror pair / median closure, C25 crust second reading
from the pavement report, one abstention for an unread curve-report row. Synthetic tokens and facts only."""
import tempfile, unittest
from pathlib import Path

import openpyxl

from samanvay import db
from samanvay.extract import curves as C, tcs_dwg as T, tcs_sched
from samanvay.extract.drawing import Line
from tests._rulefix import Pkg, keys, run


def L(text, x, y, w=10):
    return Line(text, (x - w, y - 4, x + w, y + 4), "text", 7.0)


def lab(text, x, y):
    return L(text, x, y + 12, 20)


def section(extra=(), overall=("20200",), right_earthen_x=870):
    """Divided section, centre x = 600: carriageway 7.0 and paved shoulder 2.5 printed both sides, median 1.2 once,
    earthen shoulder 1.0 left with its label; the right copy sits by a paved-shoulder label (neighbour label)."""
    vis = [L("TCS-1", 100, 40, 20),
           L("7000", 500, 200), L("7000", 700, 200), L("2500", 400, 200), L("2500", 800, 200), L("1200", 600, 200),
           L("1000", 330, 200), L("1000", right_earthen_x, 200)]
    vis += [L(t, 600, 150 - 20 * i) for i, t in enumerate(overall)] + list(extra)
    every = vis + [lab("CARRIAGEWAY", 500, 200), lab("CARRIAGEWAY", 700, 200), lab("PAVED SHOULDER", 400, 200),
                   lab("PAVED SHOULDER", 800, 200), lab("MEDIAN", 600, 200), lab("EARTHEN SHOULDER", 330, 200),
                   lab("PAVED", right_earthen_x, 200)]
    return T.read_sheet(vis, every)


def verified(tok, attr):
    return T._verified(tok.get(attr, []))


class VariantIds(unittest.TestCase):
    def sheet_id(self, title):
        vis = [L(title, 100, 40, 30), L("7000", 500, 200)]
        return T.read_sheet(vis, vis)[0]

    def test_variant_letter_kept_as_the_schedules_write_it(self):
        for title, want in (("TCS-21 (A)", "TCS-21A"), ("TCS-34(A)", "TCS-34A"), ("TCS- 52 (b)", "TCS-52B"),
                            ("TCS-68B", "TCS-68B")):
            self.assertEqual(self.sheet_id(title), want)
            self.assertEqual(self.sheet_id(title), tcs_sched.tcs_id(want))

    def test_schedule_and_drawing_join_on_the_bracketed_form(self):
        self.assertEqual(tcs_sched.tcs_id("TCS-21 (A)"), "TCS-21A")
        self.assertEqual(tcs_sched.tcs_id("TCS-21 (A)"), self.sheet_id("TCS-21(A)"))
        self.assertEqual(tcs_sched.tcs_id("TCS-21"), "TCS-21")
        self.assertEqual(tcs_sched.tcs_id("TCS - 21"), self.sheet_id("TCS-21"))

    def test_control_without_variant_unchanged(self):
        self.assertEqual(self.sheet_id("TCS-1"), "TCS-1")
        self.assertEqual(self.sheet_id("TCS- 47 (As per Schedule B)"), "TCS-47")

    def test_c15_uses_the_variant_description(self):
        p = Pkg()
        p.fact("SCHEDULE_B", "tcs_type", "description", "Built-up section", struct="TCS-21A")
        p.fact("SCHEDULE_B", "tcs_type", "description", "Open country", struct="TCS-21B")
        for t in ("TCS-21A", "TCS-21B"):
            p.fact("TCS_DRAWINGS", "tcs_type", "median_m", 2.5, page=1, struct=t, agreement=1.0)
        out = run(p.c, p.run, "C15")
        self.assertIn("cross_section_width:TCS-21A:median", keys(out, "PASS"))      # built-up minimum 2.5 m
        self.assertIn("cross_section_width:TCS-21B:median", keys(out, "FINDING"))   # open-country raised minimum

    def test_c27_matches_variant_ids(self):
        p = Pkg()
        p.fact("TCS_SCHEDULE", "tcs_type", "rows_length_m", 1000, struct="TCS-21A")
        for a, v in (("carriageway_m", 7.0), ("paved_shoulder_m", 2.5), ("median_m", 1.2)):
            p.fact("TCS_DRAWINGS", "tcs_type", a, v, page=1, struct="TCS-21A", agreement=1.0)
        out = run(p.c, p.run, "C27")
        self.assertFalse([r for r in out["all"] if "no verified carriageway" in (r["reason"] or "")])


class BaseIdFallback(unittest.TestCase):
    def c15(self, descs, devs=(), median=2.5):
        p = Pkg()
        for t, d in descs:
            p.fact("SCHEDULE_B", "tcs_type", "description", d, struct=t)
        for t, d in devs:
            p.fact("SCHEDULE_D", "deviation", f"cross_section:{t}", d)
        p.fact("TCS_DRAWINGS", "tcs_type", "median_m", median, page=1, struct="TCS-21A", agreement=1.0)
        return run(p.c, p.run, "C15")

    def test_schedule_naming_only_the_base_id_covers_the_variant(self):
        out = self.c15([("TCS-21", "Built-up section")])
        self.assertIn("cross_section_width:TCS-21A:median", keys(out, "PASS"))

    def test_variant_entry_wins_over_the_base_id(self):
        out = self.c15([("TCS-21", "Built-up section"), ("TCS-21A", "Open country")])
        self.assertIn("cross_section_width:TCS-21A:median", keys(out, "FINDING"))

    def test_deviation_naming_only_the_base_id_covers_the_variant(self):
        out = self.c15([("TCS-21", "Open country")], devs=[("TCS-21", "Median width as per TCS")], median=2.0)
        self.assertIn("cross_section_width:TCS-21A:median", keys(out, "PASS"))
        self.assertEqual(keys(out), [])


class NeighbourLabelWithoutOwnDimension(unittest.TestCase):
    """A copy sits nearest a label of an element that has no dimension of its own: pairing abstains, no crash."""

    def sheet(self, right_label, overall=(), olab=None):
        vis = [L("TCS-1", 100, 40, 20), L("7000", 500, 200), L("7000", 700, 200), L("2500", 400, 200),
               L("2500", 800, 200), L("1200", 600, 200), L("1000", 330, 200), L("1000", 870, 200)] + \
              [L(o, 600, 120) for o in overall]
        every = vis + [lab("CARRIAGEWAY", 500, 200), lab("CARRIAGEWAY", 700, 200), lab("PAVED SHOULDER", 400, 200),
                       lab("PAVED SHOULDER", 800, 200), lab("MEDIAN", 600, 200), lab("EARTHEN SHOULDER", 330, 200),
                       lab(right_label, 870, 200)] + ([lab(olab, 600, 120)] if olab else [])
        return vis, every

    def extract(self, vis, every):
        import pymupdf
        from unittest import mock
        c = db.connect(":memory:")
        doc = c.execute("SELECT * FROM document WHERE id=?",
                        (db.insert_document(c, sha256="-", rel_path="t.pdf", role="TCS_DRAWINGS"),)).fetchone()
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "t.pdf")
            pdf = pymupdf.open()
            pdf.new_page()
            pdf.save(path)
            pdf.close()
            with mock.patch.object(T.D, "text_lines", lambda page, hidden=False: every if hidden else vis):
                T.extract(c, doc, path)
        return {f["attribute"]: f for f in db.facts_for(c, entity="tcs_type")}

    def test_mirror_twin_alone_by_another_label(self):
        for label in ("SERVICE ROAD", "FOOTPATH"):
            with self.subTest(label=label):
                vis, every = self.sheet(label)
                self.assertFalse([a for a, v in T.read_sheet(vis, every)[3].items() if not v])
                got = self.extract(vis, every)
                self.assertEqual(got["carriageway_m"]["agreement"], 1.0)      # facts still stored
                self.assertEqual(got["earthen_shoulder_m"]["agreement"], 0.0)  # ambiguous element abstains
                self.assertIn("not_verifiable", got)

    def test_overall_alone_by_another_label(self):
        vis, every = self.sheet("PAVED", ("20200",), "SERVICE ROAD")
        got = self.extract(vis, every)
        self.assertEqual(got["median_m"]["agreement"], 0.0)
        self.assertEqual(got["service_road_m"]["agreement"], 0.0)
        self.assertEqual(got["earthen_shoulder_m"]["agreement"], 1.0)     # mirror twin by a paired neighbour: fine


class MedianClosure(unittest.TestCase):
    def test_one_closing_combination_verifies_the_median(self):
        tid, _, _, tok, notes = section()
        self.assertEqual(verified(tok, "median_m"), 1.2)
        self.assertIn("20200", notes["median_m"])
        self.assertEqual(verified(tok, "carriageway_m"), 7.0)

    def test_overall_printed_by_the_median_label(self):
        # the overall dimension went to the median label: the closure still picks 1.2, not the overall
        vis_extra = [L("20200", 600, 188)]
        tid, _, _, tok, notes = section(extra=vis_extra, overall=())
        self.assertEqual(verified(tok, "median_m"), 1.2)

    def test_two_closing_combinations_abstain(self):
        # 20200 = 2 x (7 + 2.5) + 1.2 and 22200 = 2 x (7 + 2.5 + 1) + 1.2: two combinations close
        tid, _, _, tok, notes = section(overall=("20200", "22200"))
        self.assertIsNone(verified(tok, "median_m"))
        self.assertNotIn("median_m", notes)

    def test_no_overall_no_closure(self):
        tid, _, _, tok, notes = section(overall=("30000",))
        self.assertIsNone(verified(tok, "median_m"))


class MirrorPair(unittest.TestCase):
    def test_twin_on_neighbour_label_is_second_reading(self):
        tid, _, _, tok, notes = section(overall=())
        self.assertEqual(verified(tok, "earthen_shoulder_m"), 1.0)
        self.assertIn("mirror", notes["earthen_shoulder_m"])
        self.assertEqual(verified(tok, "paved_shoulder_m"), 2.5)      # the neighbour keeps its own pair

    def test_asymmetric_section_not_verified(self):
        tid, _, _, tok, notes = section(overall=(), right_earthen_x=900)
        self.assertIsNone(verified(tok, "earthen_shoulder_m"))
        self.assertIsNone(verified(tok, "median_m"))                  # centre element: never its own mirror


def chain_pkg():
    """A package where C25 compares something (design msa in two documents), so its per-layer outcomes are kept."""
    p = Pkg()
    p.fact("PAVEMENT_REPORT", "param", "design_msa", 50, page=1)
    p.fact("MAIN_REPORT", "param", "design_msa", 50, page=1)
    return p


class CrustSecondReading(unittest.TestCase):
    def pkg(self, drawing_mm, report_mm=(), reason="single_token", sched_mm=None):
        p = chain_pkg()
        p.fact("PAVEMENT_REPORT", "param", "crust_dbm_mm", 50, page=2)
        for i, v in enumerate((report_mm,) if isinstance(report_mm, int) else report_mm):
            p.fact("PAVEMENT_REPORT", "param", "crust_bc_mm", v, page=3 + i)
        if sched_mm is not None:
            p.fact("SCHEDULE_D", "param", "crust_bc_mm", sched_mm, page=1)
        p.fact("TCS_DRAWINGS", "tcs_type", "crust_bc_mm", drawing_mm, page=2, struct="TCS-1", agreement=0.0)
        p.fact("TCS_DRAWINGS", "tcs_type", "not_verifiable", f"crust_bc_mm:{reason}", page=2, struct="TCS-1")
        return run(p.c, p.run, "C25")

    def test_equal_report_value_passes_as_confirmed_not_independent(self):
        out = self.pkg(50, 50)
        ok = [r for r in out["PASS"] if r["fingerprint"].split("|")[1] == "pavement_chain:crust_bc@TCS_DRAWINGS/TCS-1"]
        self.assertEqual(len(ok), 1)
        self.assertIn("read once on the drawing, confirmed by the pavement report", ok[0]["message"])
        self.assertNotIn("pavement_chain:crust_bc@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))

    def test_report_with_several_values_is_no_second_reading(self):
        out = self.pkg(30, (50, 30))
        self.assertEqual(keys(out), [])
        self.assertNotIn("pavement_chain:crust_bc@TCS_DRAWINGS/TCS-1", keys(out, "PASS"))
        self.assertIn("pavement_chain:crust_bc@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))

    def test_unverified_report_value_still_counts_as_another_value(self):
        p = chain_pkg()
        p.fact("PAVEMENT_REPORT", "param", "crust_dbm_mm", 50, page=2)
        p.fact("PAVEMENT_REPORT", "param", "crust_bc_mm", 50, page=3, agreement=0.0)   # read once, not verified
        p.fact("PAVEMENT_REPORT", "param", "crust_bc_mm", 30, page=4)
        p.fact("TCS_DRAWINGS", "tcs_type", "crust_bc_mm", 30, page=2, struct="TCS-1", agreement=0.0)
        p.fact("TCS_DRAWINGS", "tcs_type", "not_verifiable", "crust_bc_mm:single_token", page=2, struct="TCS-1")
        out = run(p.c, p.run, "C25")
        self.assertNotIn("pavement_chain:crust_bc@TCS_DRAWINGS/TCS-1", keys(out, "PASS"))

    def test_three_digit_tcs_ids(self):
        from samanvay.extract import tcs_dwg
        self.assertEqual(tcs_dwg.norm_tcs("TCS-001"), "TCS-1")
        self.assertEqual(tcs_dwg.norm_tcs("TCS-101 (B)"), "TCS-101B")

    def test_confirmed_value_still_compared_with_the_schedule(self):
        out = self.pkg(40, 40, sched_mm=50)
        self.assertIn("pavement_chain:crust_bc@TCS_DRAWINGS/TCS-1", keys(out))

    def test_unequal_abstains_naming_both(self):
        out = self.pkg(30, 40)
        self.assertEqual(keys(out), [])
        nv = [r for r in out["NOT_VERIFIABLE"] if "crust_bc@TCS_DRAWINGS" in r["fingerprint"]]
        self.assertEqual(len(nv), 1)
        self.assertIn("30 mm", nv[0]["reason"])
        self.assertIn("40 mm", nv[0]["reason"])

    def test_no_report_value_abstains_as_before(self):
        out = self.pkg(40)
        self.assertEqual(keys(out), [])
        self.assertIn("pavement_chain:crust_bc@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))

    def test_disagreeing_copies_not_verified_by_the_report(self):
        out = self.pkg(40, 40, reason="tokens_disagree")
        self.assertIn("pavement_chain:crust_bc@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))

    def test_gsb_of_a_rigid_sheet_not_matched_with_a_flexible_report(self):
        p = chain_pkg()
        p.fact("PAVEMENT_REPORT", "param", "crust_bc_mm", 40, page=3)
        p.fact("PAVEMENT_REPORT", "param", "crust_gsb_mm", 150, page=3)
        for a, v in (("crust_pqc_mm", 300), ("crust_gsb_mm", 150)):
            p.fact("TCS_DRAWINGS", "tcs_type", a, v, page=2, struct="TCS-1", agreement=0.0)
            p.fact("TCS_DRAWINGS", "tcs_type", "not_verifiable", f"{a}:single_token", page=2, struct="TCS-1")
        out = run(p.c, p.run, "C25")
        self.assertIn("pavement_chain:crust_gsb@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))


class UnreadCurveRow(unittest.TestCase):
    def test_one_abstention_for_the_row(self):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Curves"
        ws.append(["Sr. No.", "Start Station", "End Station", "Radius", "Transition Length", "Super Elevation",
                   "Design Speed"])
        ws.append([1, "1+100.00m", "1+300.00m", "1000.000m", 40, 0.05, "100 km/h"])
        ws.append([2, "2+100.00m", "2+400.00m", "=900/2", "=40", "=0.05", "=100"])   # never calculated
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "terrain", "Plain")
        p.fact("SCHEDULE_D", "param", "design_speed_kmph", 100)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "c.xlsx"
            wb.save(path)
            did = p.doc("CURVE_REPORT")
            C.extract(p.c, p.c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), str(path))
        cov = db.facts_for(p.c, "curve", "not_verifiable")
        self.assertEqual(len(cov), 1)
        self.assertTrue(cov[0]["value"].startswith("row:uncached formula"))
        out = run(p.c, p.run, "C09", "C10", "C11", "C35")
        nv = out.get("NOT_VERIFIABLE", [])
        self.assertEqual([(r["rule_id"], r["key_chainage_m"]) for r in nv], [("C09", 2100)])
        self.assertIn("C35", nv[0]["reason"])
        normal = {r["rule_id"] for r in out["all"] if r["key_chainage_m"] == 1100}
        self.assertEqual(normal, {"C09", "C10", "C11", "C35"})   # the readable row is checked by every rule


if __name__ == "__main__":
    unittest.main()
