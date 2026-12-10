"""Rule-defect fixes (T-57): each general fix has a case that must be caught and a control that must pass."""
import unittest

from tests._rulefix import Pkg, keys, run


class C15Deferral(unittest.TestCase):
    def pkg(self, deferral):
        p = Pkg()
        p.fact("TCS_DRAWINGS", "tcs_type", "paved_shoulder_m", "1.5", struct="TCS-1", page=2)
        p.fact("TCS_DRAWINGS", "tcs_type", "earthen_shoulder_m", "1.0", struct="TCS-1", page=2)
        p.fact("SCHEDULE_D", "deviation_ref", "cross_section", deferral, struct="2.5", page=5)
        return run(p.c, p.run, "C15")

    def test_named_element_deferral_passes(self):
        out = self.pkg("Shoulders: Width of Paved Shoulder varies as per Typical Cross Section drawings")
        self.assertNotIn("cross_section_width:TCS-1:paved_shoulder", keys(out))
        self.assertIn("cross_section_width:TCS-1:paved_shoulder", keys(out, "PASS"))
        self.assertIn("cross_section_width:TCS-1:earthen_shoulder", keys(out))   # not named: still reported

    def test_generic_deferral_with_schedule_b_value_passes(self):
        p = Pkg()
        p.fact("TCS_DRAWINGS", "tcs_type", "earthen_shoulder_m", "1.0", struct="TCS-1", page=2)
        p.fact("SCHEDULE_D", "deviation_ref", "cross_section", "Typical Cross Section: as given in Schedule B",
               struct="2.10", page=5)
        p.fact("SCHEDULE_B", "page", "text", "2.5.7 The project highway shall have earthen shoulder of 1.0m on "
               "either side.", page=6)
        self.assertIn("cross_section_width:TCS-1:earthen_shoulder", keys(run(p.c, p.run, "C15"), "PASS"))

    def test_generic_deferral_is_advisory(self):
        out = self.pkg("Typical Cross Section: chainage-wise cross sections as given in Schedule B")
        sev = {f["fingerprint"].split("|")[1]: f["severity"] for f in out["FINDING"]}
        self.assertEqual(sev["cross_section_width:TCS-1:paved_shoulder"], "Advisory")


class C06Exemptions(unittest.TestCase):
    def test_chain_input_and_lump_sum_not_flagged(self):
        from samanvay.extract.estimate import overrides
        rows = ([["Item", "Amt", "Unit"]] + [[f"i{k}", f"={k}+1", ""] for k in range(15)]
                + [["c", 9, ""], ["MLFF (Lump Provision)", 15, ""], ["y", 4, "LS"]])
        self.assertEqual(list(overrides(rows)), [(16, 1)])            # only the plain typed amount
        rows = [["Item", "Qty"], ["a", 5], ["b", "=+B2"]] + [[f"i{k}", f"=B{k + 3}*2"] for k in range(8)] + [["z", 3]]
        self.assertEqual(list(overrides(rows)), [(11, 1)])            # B2 heads a chain (=+B2): an input


class C09RestrictedStretch(unittest.TestCase):
    def test_minimum_radius_from_stretch_speed(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "terrain", "Plain / Rolling")
        for a, v in (("from_m", 138500), ("to_m", 140500), ("speed_kmph", 80)):
            p.fact("SCHEDULE_D", "speed_restriction", a, v, page=11, text="row 7")   # one extract per fact
        ex = p.c.execute("SELECT extract_id FROM fact WHERE entity='speed_restriction'").fetchall()
        p.c.execute("UPDATE fact SET extract_id=? WHERE entity='speed_restriction'", (ex[0][0],))
        for ch, r in ((139000, 230), (139500, 200), (150000, 230)):
            p.fact("CURVE_REPORT", "curve", "radius_m", r, chainage_m=ch, struct=f"HC@{ch}", sheet="HCR", cell=f"H{ch}")
        out = run(p.c, p.run, "C09")
        f = {k: x for x in out["FINDING"] for k in [x["fingerprint"].split("|")[1]]}
        self.assertNotIn("curve_radius:HC@139000", f)               # 230 m >= 229 m at 80 km/h
        self.assertIn("229", f["curve_radius:HC@139500"]["required_value"])
        self.assertEqual(f["curve_radius:HC@139500"]["severity"], "Major")
        self.assertEqual(f["curve_radius:HC@150000"]["severity"], "Critical")   # outside the stretch: 250 m applies


class BlankCurveCells(unittest.TestCase):
    def test_large_radius_needs_no_superelevation_or_transition(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "terrain", "Plain / Rolling")
        for ch, r in ((20000, 1500), (30000, 600)):
            for a, v in (("radius_m", r), ("design_speed_kmph", 80)):
                p.fact("CURVE_REPORT", "curve", a, v, chainage_m=ch, struct=f"HC@{ch}", sheet="HCR")
        out = run(p.c, p.run, "C11", "C35")
        self.assertEqual(keys(out, "PASS"), ["superelevation:HC@20000", "transition:HC@20000"])  # 1500 >= 1140 m
        nv = {r["fingerprint"].split("|")[1]: r["reason"] for r in out["NOT_VERIFIABLE"]}
        self.assertIn("is required", nv["superelevation:HC@30000"])


class C01EveryLength(unittest.TestCase):
    def test_each_wrong_length_mention_is_flagged(self):
        p = Pkg()
        p.fact("SCHEDULE_B", "project", "start_m", 119000)
        p.fact("SCHEDULE_B", "project", "end_m", 175230)
        p.fact("PATSC_PPT", "param", "project_length_km", "56.23", page=15)
        p.fact("PATSC_PPT", "param", "project_length_km", "5.357", page=1)      # another project's figure
        p.fact("MAIN_REPORT", "param", "project_length_km", "56.230", page=57)
        out = run(p.c, p.run, "C01")
        self.assertEqual(keys(out), ["project_limits:PATSC_PPT.length"])
        self.assertIn("5.357 km (p.1)", out["FINDING"][0]["message"])
        self.assertIn("project_limits:MAIN_REPORT.length", keys(out, "PASS"))


class RangeTables(unittest.TestCase):
    def table(self, header, body):
        from types import SimpleNamespace
        return SimpleNamespace(header=header, body=body, ncols=len(header))

    def test_columns_and_units(self):
        from samanvay.extract import ranges as R
        t = self.table(["Sr. No.", "Chainage From", "Chainage To", "Total Length (m) To", "Side To", "Remarks To"],
                       [["1", "120+000", "120+450", "450", "LHS", "-"], ["2", "121+000", "121+300", "310", "LHS", "-"],
                        ["", "Total", "", "760", "", ""]])
        rows = R.table_rows(t)
        self.assertEqual([(a, b, v) for _, a, b, v, _, _, tot in rows if not tot], [(120000, 120450, 450), (121000, 121300, 310)])
        self.assertEqual([v for *_, v, _, _, tot in rows if tot], [760])
        km = self.table(["S.No", "From", "To", "Length"], [["1", "10+000", "10+450", "0.45"], ["2", "11+000", "12+000", "1.0"]])
        self.assertEqual([v for _, _, _, v, *_ in R.table_rows(km)], [450, 1000])        # unit inferred: km
        self.assertEqual(R.table_rows(self.table(["S.No", "Location", "Side"], [["1", "10+000", "LHS"]])), [])

    def pkg(self, rows, total=None, page=5):
        from samanvay import db
        p = Pkg()

        def row(attrs, ch, y):   # one extract per table row, as extract/ranges.py stores it
            ex = db.insert_extract(p.c, doc_id=p.doc("SCHEDULE_B"), page=page, bbox=f"[0, {y}, 1, {y + 1}]",
                                   extractor="ranges", text="row")
            for at, v in attrs:
                db.insert_fact(p.c, extract_id=ex, entity="range_row", key_chainage_m=ch, key_struct="T5.1",
                               attribute=at, value=str(v), source_role="SCHEDULE_B")
        for y, (a, b, ln, g) in enumerate(rows):
            row((("from_m", a), ("to_m", b), ("length_m", ln), ("round_m", 0.5), ("group", g)), a, y * 10)
        if total is not None:
            row((("stated_total_m", total), ("round_m", 0.5)), None, 999)
        return p

    def test_junction_row_counts_arms(self):
        p = self.pkg([(0, 100, 400, "")])
        from samanvay import db
        p.c.execute("UPDATE extract SET text='1 | 0+000 | 0+100 | 400 | Vadi junction (NH-44)'")
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])

    def test_row_length_total_and_overlap(self):
        ok = self.pkg([(120000, 120450, 450, "LHS"), (121000, 121300, 600, "BHS"), (120000, 120450, 450, "RHS")], 1500)
        self.assertEqual(keys(run(ok.c, ok.run, "C42")), [])          # 600 = both sides of 300; overlap not checked
        bad = self.pkg([(120000, 120450, 540, "LHS"), (120400, 121300, 900, "LHS")], 1400)
        out = run(bad.c, bad.run, "C42")
        msgs = " | ".join(f["message"] for f in out["FINDING"])
        self.assertIn("states Length 540 m, but To - From is 450 m", msgs)
        self.assertNotIn("overlaps", msgs)
        self.assertIn("stated Total 1400 m, the rows add up to 1440 m", msgs)


class RulingSpeed(unittest.TestCase):
    def test_restricted_mention_is_not_the_ruling_speed(self):
        from samanvay.rules.geometry import _ruling
        from samanvay.rules.engine import Ctx
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "design_speed_kmph", "80", page=4, text="design speed is restricted at 80 kmph")
        ctx = Ctx(p.c, p.run, {"params": {"speed_ruling_plain_kmh": 100, "speed_ruling_hilly_kmh": 60}}, {})
        self.assertEqual(_ruling(ctx, False)[0], 100)
        p.fact("SCHEDULE_D", "param", "design_speed_kmph", "100", page=1, text="Design speed 100 km/h")
        self.assertEqual(_ruling(ctx, False)[0], 100)
        self.assertIn("Schedule D", _ruling(ctx, False)[1])


class SecondPass(unittest.TestCase):
    def test_unqualified_mention_matches_any_earlier_value(self):
        p = Pkg()
        p.fact("COST_ESTIMATE", "param", "tpc_cr", "1252.581037", sheet="RECAP (HAM)", cell="C45")
        p.fact("MAIN_REPORT", "param", "tpc_cr", "1252.58", page=58, text="Total Project Cost (HAM) 1252.58 Cr")
        p.fact("PATSC_PPT", "param", "tpc_cr", "1252.58", page=27, text="TPC 1252.58 Cr")
        self.assertEqual(keys(run(p.c, p.run, "C07")), [])

    def test_km_length_and_own_length_roads(self):
        from samanvay import db
        p = Pkg()
        for ent, a, b, ln in (("bypass", 149000, 150500, 1.5), ("slip_road", 144700, 145100, 450)):
            ex = db.insert_extract(p.c, doc_id=p.doc("SCHEDULE_B"), page=9, extractor="sch_b", text="row")
            for at, v in (("from_m", a), ("to_m", b), ("length_m", ln)):
                db.insert_fact(p.c, extract_id=ex, entity=ent, key_chainage_m=a, attribute=at, value=str(v),
                               source_role="SCHEDULE_B")
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])


class C42LeavesTcsRows(unittest.TestCase):
    def test_tcs_rows_left_to_c02(self):
        from samanvay import db
        p = Pkg()
        ex = db.insert_extract(p.c, doc_id=p.doc("SCHEDULE_B"), page=17, extractor="sch_b", text="row")
        for at, v in (("from_m", 1000), ("to_m", 1730), ("length_m", 866)):
            db.insert_fact(p.c, extract_id=ex, entity="tcs_row", key_chainage_m=1000, attribute=at, value=str(v),
                           source_role="SCHEDULE_B")
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])


class C42TotalBesideOtherTable(unittest.TestCase):
    """A range table's Total on a page whose rows another extractor also read is still checked when no rule checks
    that other table's total."""
    def pkg(self, total):
        from samanvay import db
        p = Pkg()
        d = p.doc("SCHEDULE_D")
        for a, b in ((1000, 1500), (2000, 2600)):
            ex = db.insert_extract(p.c, doc_id=d, page=11, extractor="sch_cd", text="restricted")
            for at, v in (("from_m", a), ("to_m", b)):
                db.insert_fact(p.c, extract_id=ex, entity="speed_restriction", key_chainage_m=a, attribute=at,
                               value=str(v), source_role="SCHEDULE_D")
            ex = db.insert_extract(p.c, doc_id=d, page=11, extractor="ranges", text="row")
            for at, v in (("from_m", a), ("to_m", b), ("length_m", b - a)):
                db.insert_fact(p.c, extract_id=ex, entity="range_row", key_chainage_m=a, key_struct="T11.1",
                               attribute=at, value=str(v), source_role="SCHEDULE_D")
        ex = db.insert_extract(p.c, doc_id=d, page=11, extractor="ranges", text="Total")
        db.insert_fact(p.c, extract_id=ex, entity="range_row", key_chainage_m=9999, key_struct="T11.1",
                       attribute="stated_total_m", value=str(total), source_role="SCHEDULE_D")
        return p

    def test_wrong_total_caught_right_total_passes(self):
        p = self.pkg(1300)
        self.assertTrue(any("schedule_total" in k for k in keys(run(p.c, p.run, "C42"))))
        p = self.pkg(1100)
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])


class C15EverySheet(unittest.TestCase):
    """A cross-section type drawn on several sheets: a narrower verified width on a later sheet is checked; an
    unverified single reading on a later sheet is not."""
    def pkg(self, later, agreement):
        from samanvay import db
        p = Pkg()
        d = p.doc("TCS_DRAWINGS")
        for page, v, a in ((10, "7.0", 1), (12, later, agreement)):
            ex = db.insert_extract(p.c, doc_id=d, page=page, extractor="tcs_dwg", text="CARRIAGEWAY", agreement=a)
            db.insert_fact(p.c, extract_id=ex, entity="tcs_type", key_struct="TCS-8", attribute="carriageway_m",
                           value=v, source_role="TCS_DRAWINGS")
            ex = db.insert_extract(p.c, doc_id=d, page=page, extractor="tcs_dwg", text="lanes", agreement=1)
            db.insert_fact(p.c, extract_id=ex, entity="tcs_type", key_struct="TCS-8", attribute="lanes", value="4",
                           source_role="TCS_DRAWINGS")
        return p

    def test_narrower_later_sheet_flagged(self):
        p = self.pkg("4.15", 1)
        self.assertIn("cross_section_width:TCS-8:carriageway", keys(run(p.c, p.run, "C15")))

    def test_unverified_later_sheet_ignored(self):
        p = self.pkg("4.15", 0)
        self.assertEqual(keys(run(p.c, p.run, "C15")), [])


if __name__ == "__main__":
    unittest.main()
