"""Loop 2 (B2): Schedule C section reader + C21, C29 related highways, C41 page identity, Sch D row cells,
C22-REF volumes referred to as attached but not submitted. Synthetic text and tables only."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf

from samanvay import db
from samanvay.extract import sch_cd
from samanvay.rules import completeness as M
from samanvay.tables import Table
from tests._rulefix import Pkg, keys, run

FIX = Path(__file__).resolve().parent / "fixtures" / "synth_v1"


def lines(*txts, page=3):
    """page_lines-shaped rows [(page, y, bbox, text)] for synthetic text lines."""
    return [(page, 10.0 * i, [0, 10 * i, 400, 10 * i + 8], t) for i, t in enumerate(txts)]


SCH_C = lines("PROJECT FACILITIES",
              "4.", "Toll Plaza",                      # number and title on separate lines
              "The toll plaza details are given in Annex-II.",
              "5.", "Truck Lay Byes",
              "6. Bus Shelter (Clause No. 12.7)",
              "Bus shelters shall be built at the locations in the table",   # no full stop: line start
              "Bus Bays shall be provided at 07 locations as mentioned in plan.",
              "7. Highway Patrol",
              "Traffic aid posts shall be provided at each toll plaza and rest area location.",
              "No rest area shall be provided in this project.",
              "8.1 Wayside Amenities",
              "Deleted")


def pkg_c(sch_lines=SCH_C):
    p = Pkg()
    doc = {"id": p.doc("SCHEDULE_C"), "role": "SCHEDULE_C"}
    st = {"headings": 0, "facility_sections": 0}
    sch_cd.sch_c_sections(p.c, doc, sch_lines, st)
    for role in ("SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_D"):
        p.doc(role)
    return p, st


class ScheduleCSections(unittest.TestCase):
    def test_headings_split_over_two_lines(self):
        secs = sch_cd.sections(SCH_C)
        self.assertEqual([(s["no"], s["title"]) for s in secs],
                         [("4", "Toll Plaza"), ("5", "Truck Lay Byes"), ("6", "Bus Shelter (Clause No. 12.7)"),
                          ("7", "Highway Patrol"), ("8.1", "Wayside Amenities")])

    def test_presence_from_heading_and_provision_sentence(self):
        got = {ft for _, _, ft, _ in sch_cd.section_facilities(sch_cd.sections(SCH_C))}
        # planted: headings (toll, truck, shelter) and a provision sentence (bus bays) under a heading
        self.assertTrue({"toll_plaza", "truck_layby", "bus_shelter", "bus_bay"} <= got, got)
        # control: an incidental mention, a negated sentence and a deleted section give no rest area
        self.assertNotIn("rest_area", got)

    def test_roman_and_lettered_headings(self):
        secs = sch_cd.sections(lines("IV.", "Truck Lay-byes", "(a) Rest Areas", "(ii) Toll Plaza", "(b) Toll plaza;"))
        self.assertEqual([(s["no"], s["title"]) for s in secs],
                         [("IV", "Truck Lay-byes"), ("(a)", "Rest Areas"), ("(ii)", "Toll Plaza")])   # list item ';'

    def test_sentence_before_first_heading_is_not_read(self):
        got = sch_cd.section_facilities(sch_cd.sections(lines("Rest areas shall be provided at Ch 10+000.")))
        self.assertEqual(got, [])

    def test_classified_table_without_chainage_is_present(self):
        p = Pkg()
        doc = {"id": p.doc("SCHEDULE_C"), "role": "SCHEDULE_C"}
        st = {k: 0 for k in ("facility_rows", "facility_rows_parsed", "facility_rows_reference", "facts",
                             "facility_sections")}

        def table(heading, raw):
            t = Table(page=4, bbox=(0, 0, 500, 100), raw=raw, row_bboxes=[(0, 20 * i, 500, 20 * i + 20)
                                                                          for i in range(len(raw))],
                      header=raw[0], header_rows=1)
            t.heading = heading
            return t

        lights = table("8. Highway Lighting", [["Sl", "Location", "Remarks"], ["1", "At all junctions", "-"]])
        other = table("3. Road Signs", [["Sl", "Item", "Number"], ["1", "Cautionary signs", "40"]])
        sch_cd.sch_c_tables(p.c, doc, [lights, other], st)
        got = [(f["value"], f["page"]) for f in db.facts_for(p.c, "facility_section", "type")]
        self.assertEqual(got, [("lighting", 4)])                       # control: the sign table gives nothing
        self.assertEqual(db.facts_for(p.c, "facility", "type"), [])   # no chainage row: C19 is not fed

    def test_only_the_schedules_pages_are_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp, "combined.pdf"))
            d = pymupdf.open()
            for txt in ("1. Rest Areas", "2. Toll Plaza\n3. Highway Lighting"):
                d.new_page().insert_text((72, 72), txt)
            d.save(path)
            d.close()
            c = db.connect(":memory:")
            doc = c.execute("SELECT * FROM document WHERE id=?", (db.insert_document(c, sha256="-", rel_path="x.pdf",
                                                                                      role="SCHEDULE_C"),)).fetchone()
            st = sch_cd.extract(c, doc, path, pages=[1])
        self.assertEqual(sorted(f["value"] for f in db.facts_for(c, "section", "heading")), ["Highway Lighting", "Toll Plaza"])
        self.assertEqual(st["headings"], 2)

    def test_heading_failure_keeps_table_facts(self):
        c = db.connect(":memory:")
        doc = c.execute("SELECT * FROM document WHERE id=?", (db.insert_document(c, sha256="-", rel_path="c.pdf",
                                                                                  role="SCHEDULE_C"),)).fetchone()
        with mock.patch.object(sch_cd.sch_b, "page_lines", side_effect=RuntimeError("broken")):
            st = sch_cd.extract(c, doc, str(FIX / "03_schedule_C.pdf"))
        self.assertEqual((st["not_read"], st["headings_not_read"], st["headings"]), (0, 1, 0))
        self.assertTrue(db.facts_for(c, "facility", "type"))

    def test_fixture_schedule_c_headings(self):
        c = db.connect(":memory:")
        d = db.insert_document(c, sha256="-", rel_path="c.pdf", role="SCHEDULE_C")
        st = sch_cd.extract(c, c.execute("SELECT * FROM document WHERE id=?", (d,)).fetchone(), str(FIX / "03_schedule_C.pdf"))
        self.assertGreaterEqual(st["headings"], 4)
        got = {f["value"] for f in db.facts_for(c, "facility_section", "type")}
        self.assertTrue({"bus_bay", "truck_layby", "toll_plaza", "lighting"} <= got, got)


class C21(unittest.TestCase):
    def test_schedule_c_items_from_sections(self):
        p, st = pkg_c()
        out = run(p.c, p.run, "C21")
        self.assertEqual(keys(out), [])
        passed = {r["fingerprint"].split("|")[1]: r for r in out["PASS"]}
        for k in ("toll_plaza", "truck_layby", "bus_bay", "rest_area"):
            self.assertIn(f"missing_section:SCHEDULE_C/{k}", passed)
        # control: rest area in no document at all -> PASS, worded as such
        self.assertIn("no other document provides it", passed["missing_section:SCHEDULE_C/rest_area"]["message"])
        self.assertNotIn("missing_section:SCHEDULE_C/rest_area", keys(out, "NOT_VERIFIABLE"))

    GENERAL = lines("1. General", "The Project Facilities are described below.", "2. Toll Plaza",
                    "3. Highway Lighting")

    def test_facility_elsewhere_but_not_in_schedule_c_is_a_finding(self):
        p, _ = pkg_c(self.GENERAL)
        for ch in (12000, 25000):   # planted: Schedule B lists two truck lay-byes
            p.fact("SCHEDULE_B", "facility", "type", "truck_layby", chainage_m=ch, struct=f"TRUCK_LAYBY@{ch}", page=7)
        p.fact("COST_ESTIMATE", "boq_item", "description", "Construction of rest area complex", struct="12.4")
        p.fact("COST_ESTIMATE", "boq_item", "qty", "1", struct="12.4")
        p.fact("MAIN_REPORT", "page", "text", "Need of bus bays.\nBus bays shall be provided at 4 villages.", page=40)
        out = run(p.c, p.run, "C21")
        self.assertEqual(keys(out), ["missing_section:SCHEDULE_C/bus_bay", "missing_section:SCHEDULE_C/rest_area",
                                     "missing_section:SCHEDULE_C/truck_layby"])
        f = {r["fingerprint"].split("|")[1]: r for r in out["FINDING"]}
        self.assertEqual(f["missing_section:SCHEDULE_C/truck_layby"]["severity"], "Major")
        self.assertIn("Schedule B p.7", f["missing_section:SCHEDULE_C/truck_layby"]["observed_value"])

    def test_estimate_line_with_zero_quantity_is_not_evidence(self):
        p, _ = pkg_c(self.GENERAL)
        p.fact("COST_ESTIMATE", "boq_item", "description", "Rest area", struct="12.4")
        p.fact("COST_ESTIMATE", "boq_item", "qty", "0", struct="12.4")
        out = run(p.c, p.run, "C21")
        self.assertIn("missing_section:SCHEDULE_C/rest_area", keys(out, "PASS"))

    PLAIN = lines("1. General", "2. Road Signs", "3. Road Markings", "4. Boundary Stones")

    def test_estimate_evidence_for_every_item_kind(self):
        priced = {"toll_plaza": "Construction of toll plaza building", "lighting": "Providing high mast lighting 20 m",
                  "truck_layby": "Paving of truck lay-bye", "bus_bay": "Passenger shelter with seating",
                  "rest_area": "Rest area complex"}
        self.assertEqual({t for t, _ in M.C21_RX}, {f for r, _, _, f in M.SCH_ITEMS if r == "SCHEDULE_C"})
        for kind, desc in priced.items():
            with self.subTest(kind=kind):
                p, _ = pkg_c(self.PLAIN)
                p.fact("COST_ESTIMATE", "boq_item", "description", desc, struct="9.1")
                p.fact("COST_ESTIMATE", "boq_item", "qty", "6", struct="9.1")
                self.assertEqual(keys(run(p.c, p.run, "C21")), [f"missing_section:SCHEDULE_C/{kind}"])

    def test_forest_area_is_not_a_rest_area(self):
        p, _ = pkg_c(self.PLAIN)
        p.fact("COST_ESTIMATE", "boq_item", "description", "Compensatory afforestation in forest area", struct="9.2")
        p.fact("COST_ESTIMATE", "boq_item", "qty", "2", struct="9.2")
        out = run(p.c, p.run, "C21")
        self.assertNotIn("missing_section:SCHEDULE_C/rest_area", keys(out))
        self.assertIn("missing_section:SCHEDULE_C/rest_area", keys(out, "PASS"))

    def test_every_facility_in_a_heading_title_counts(self):
        p, _ = pkg_c(lines("1. General", "2. Truck Lay-byes and Bus Bays", "3. Lighting at Toll Plaza", "4. Signs"))
        p.fact("SCHEDULE_B", "facility", "type", "truck_layby", chainage_m=12000, page=7)
        p.fact("MAIN_REPORT", "page", "text", "Intro.\nLighting shall be provided at all junctions.", page=4)
        out = run(p.c, p.run, "C21")
        self.assertEqual(keys(out), [])
        for k in ("truck_layby", "bus_bay", "lighting", "toll_plaza"):
            self.assertIn(f"missing_section:SCHEDULE_C/{k}", keys(out, "PASS"))

    def test_facilities_list_item_is_presence_not_heading(self):
        sch = lines("1.", "Project Facilities", "Such Project Facilities shall include:", "e)", "Truck lay-bay;",
                    "f) Highway lighting; and", "2. General", "3. Road Signs")
        p, st = pkg_c(sch)
        self.assertEqual(st["headings"], 3)                                   # list items are not headings
        got = {f["value"] for f in db.facts_for(p.c, "facility_section", "type") if f["text"].startswith("list:")}
        self.assertEqual(got, {"truck_layby", "lighting"})
        p.fact("SCHEDULE_B", "facility", "type", "truck_layby", chainage_m=12000, page=7)
        out = run(p.c, p.run, "C21")
        self.assertNotIn("missing_section:SCHEDULE_C/truck_layby", keys(out))
        self.assertIn("missing_section:SCHEDULE_C/truck_layby", keys(out, "PASS"))

    def test_too_few_headings_abstains(self):
        for n in (1, 2):
            p, _ = pkg_c(self.GENERAL[:2 * n - 1] if n == 1 else self.GENERAL[:3])
            p.fact("SCHEDULE_B", "facility", "type", "truck_layby", chainage_m=12000, page=7)
            out = run(p.c, p.run, "C21")
            self.assertEqual(keys(out), [], n)
            self.assertIn("missing_section:SCHEDULE_C/truck_layby", keys(out, "NOT_VERIFIABLE"), n)

    def test_unread_schedule_abstains(self):
        p, _ = pkg_c(lines("Some text with no numbered heading."))
        out = run(p.c, p.run, "C21")
        self.assertIn("missing_section:SCHEDULE_C/rest_area", keys(out, "NOT_VERIFIABLE"))
        p, _ = pkg_c()   # headings read, but a page without text layer: absence is not trusted
        db.insert_page(p.c, doc_id=p.docs["SCHEDULE_C"], no=9, w=1, h=1, text_chars=0, kind="raster", role="SCHEDULE_C")
        out = run(p.c, p.run, "C21")
        self.assertIn("missing_section:SCHEDULE_C/rest_area", keys(out, "NOT_VERIFIABLE"))


class C22Once(unittest.TestCase):
    def pkg(self, text):
        p = Pkg()
        for role in ("MAIN_REPORT", "PAVEMENT_REPORT", "COST_ESTIMATE", "PLAN_PROFILE", "TCS_DRAWINGS"):
            p.doc(role)
        p.fact("SCHEDULE_B", "page", "text", text, page=12)
        return run(p.c, p.run, "C22", "C22-REF")

    def test_referred_missing_volume_reported_once(self):
        out = self.pkg("GADs of all structures are attached in the drawing volume.")
        self.assertEqual(keys(out), ["missing_section:GAD@referred"])
        self.assertEqual([r["rule_id"] for r in out["FINDING"]], ["C22-REF"])

    def test_unreferred_missing_volume_stays_with_c22(self):
        out = self.pkg("Structures are listed in Annex-I.")
        self.assertEqual(keys(out), ["missing_section:GAD"])
        self.assertEqual([r["rule_id"] for r in out["FINDING"]], ["C22"])


class C29(unittest.TestCase):
    def pkg(self, extra):
        p = Pkg(names={"MAIN_REPORT": "NH-999X Main Report.pdf"})
        p.fact("MAIN_REPORT", "page", "text", "Four-laning of NH-999X. NH-999X project.", page=1)
        for page, txt in enumerate(extra, start=2):
            p.fact("TRAFFIC_REPORT", "page", "text", txt, page=page)
        return run(p.c, p.run, "C29")

    def test_number_explained_once_is_related(self):
        out = self.pkg(["The project ends at its junction with NH-996.",
                        "Traffic counts were taken on NH-996 near the toll plaza.",       # bare mention
                        "During works traffic diversion to NH-995 is planned.",           # 'diversion'
                        "Traffic of NH-995 counted at the survey station."])
        self.assertEqual(keys(out), [])
        self.assertIn("foreign_text:NH-996", keys(out, "PASS"))
        self.assertIn("foreign_text:NH-995", keys(out, "PASS"))

    def test_number_never_explained_is_reported(self):
        out = self.pkg(["Traffic counts were taken on NH 998Y.", "NH 998Y volumes are tabulated below."])
        self.assertEqual(keys(out), ["foreign_text:NH-998Y"])

    def test_divert_stems(self):
        for w in ("diversion", "diverted", "divert", "diverts"):
            m = M.NH.search(f"traffic {w} to NH-12")
            self.assertTrue(M._explained(f"traffic {w} to NH-12", m), w)


class C41(unittest.TestCase):
    def key(self, nos):
        p = Pkg()
        d = p.doc("MAIN_REPORT")
        for n in range(1, 12):
            db.insert_page(p.c, doc_id=d, no=n, w=1, h=1, text_chars=0 if n in nos else 500,
                           kind="raster" if n in nos else "text", role="MAIN_REPORT")
        return keys(run(p.c, p.run, "C41"))

    def test_page_list_in_key(self):
        self.assertEqual(self.key({3, 4, 5, 9}), ["unreadable_page:MAIN_REPORT@p3-5,9"])
        self.assertEqual(self.key({9}), ["unreadable_page:MAIN_REPORT@p9"])   # changed list: new identity

    def test_long_list_is_hashed_and_stable(self):
        nos = list(range(1, 400, 2))
        a, b = M.page_ident(nos), M.page_ident(reversed(nos))
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("h") and len(a) == 11)
        self.assertNotEqual(a, M.page_ident(nos[:-1]))


class ScheduleDRows(unittest.TestCase):
    def rows(self, clause, item, desc):
        p = Pkg()
        raw = [["Sl", "Item", "Clause", "Description of deviation"], ["1", item, clause, desc]]
        t = Table(page=5, bbox=(0, 0, 500, 100), raw=raw, row_bboxes=[(0, 0, 500, 50), (0, 50, 500, 100)],
                  header=raw[0], header_rows=1)
        t.heading = "Deviations"
        st = {k: 0 for k in ("deviation_rows", "deviations", "deviation_refs", "facts", "params", "d1_rows")}
        sch_cd.sch_d_tables(p.c, {"id": p.doc("SCHEDULE_D"), "role": "SCHEDULE_D"}, [t], st)
        return db.facts_for(p.c, "deviation_row"), db.facts_for(p.c, "deviation")

    def test_cells_as_separate_values(self):
        rows, devs = self.rows("2.6", "Paved Shoulder", "Paved shoulder reduced from 2.5 m to 1.5 m at Ch 12+000")
        got = {f["attribute"]: f["value"] for f in rows}
        self.assertEqual(got, {"clause": "2.6", "item": "Paved Shoulder",
                               "description": "Paved shoulder reduced from 2.5 m to 1.5 m at Ch 12+000"})
        self.assertEqual({(f["extract_id"], f["page"], f["key_struct"]) for f in rows},
                         {(devs[0]["extract_id"], 5, "2.6")})                 # same row identity and page
        self.assertEqual(devs[0]["value"], "Paved Shoulder: Paved shoulder reduced from 2.5 m to 1.5 m at Ch 12+000")

    def test_empty_cell_gives_no_value(self):
        rows, devs = self.rows("", "Median", "Median width reduced in built-up stretches")
        self.assertEqual(sorted(f["attribute"] for f in rows), ["description", "item"])
        self.assertTrue(devs)


class C22Ref(unittest.TestCase):
    def out(self, text, with_gad=False):
        p = Pkg()
        for role in ("MAIN_REPORT", "PLAN_PROFILE", "TCS_DRAWINGS"):
            p.doc(role)
        if with_gad:
            p.doc("GAD")
        p.fact("SCHEDULE_B", "page", "text", text, page=12)
        p.fact("SCHEDULE_A", "page", "text", "The General Arrangement Drawings are enclosed as Annex-III.", page=3)
        return run(p.c, p.run, "C22-REF")

    def test_referred_volume_missing(self):
        out = self.out("Details of the structures: GADs of all structures are attached in the drawing volume.")
        self.assertEqual(keys(out), ["missing_section:GAD@referred"])
        f = out["FINDING"][0]
        self.assertIn("Schedule A p.3", f["observed_value"])
        self.assertIn("Schedule B p.12", f["observed_value"])
        self.assertEqual(f["severity"], "Minor")

    def test_volume_in_package_raises_nothing(self):
        out = self.out("GADs of all structures are attached in the drawing volume.", with_gad=True)
        self.assertEqual(keys(out), [])
        self.assertIn("missing_section:GAD@referred", keys(out, "PASS"))

    def test_mention_without_attached_wording_raises_nothing(self):
        p = Pkg()
        p.fact("SCHEDULE_B", "page", "text", "GADs shall be prepared as per IRC:SP:84. The plan is attached. "
               "The general arrangement drawings shall be attached by the Contractor. GAD not enclosed.", page=12)
        self.assertEqual(keys(run(p.c, p.run, "C22-REF")), [])

    def test_attached_introducing_a_nil_list_refers_to_nothing(self):
        p = Pkg()
        p.fact("SCHEDULE_B", "page", "text", "7.4.2 Road over-bridges\nRoad over-bridges shall be provided at the "
               "following level crossings, as per GAD drawings attached:\nSl. No.\nChainage\nRemarks\nNil\n"
               "7.4.3 Road under-bridges\nshall be provided at the following crossings, as per GAD drawings "
               "attached:\nSl. No.\nLocation\nNIL\n", page=38)
        self.assertEqual(keys(run(p.c, p.run, "C22-REF")), [])
        p.fact("SCHEDULE_B", "page", "text", "7.4.2 Road over bridges shall be provided at the following "
               "locations, as per GAD drawings attached: \n \n", page=40)
        p.fact("SCHEDULE_B", "page", "text", "Sl. No.\nChainage\nRemarks\nNil\n7.4.3 Road under bridges", page=41)
        self.assertEqual(keys(run(p.c, p.run, "C22-REF")), [])       # the Nil list continues on the next page
        p.fact("SCHEDULE_B", "page", "text", "7.3.2 New bridges shall be built at the following locations, as per "
               "GAD drawings attached:\nSl. No.\nChainage\n1\n7+135\nMajor bridge\n7.3.3 Repairs", page=36)
        self.assertEqual(keys(run(p.c, p.run, "C22-REF")), ["missing_section:GAD@referred"])


if __name__ == "__main__":
    unittest.main()
