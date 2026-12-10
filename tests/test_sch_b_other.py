import io, json, unittest
from contextlib import redirect_stdout
from pathlib import Path

from samanvay import agg, db
from samanvay.extract import sch_b

FIX = Path(__file__).parent / "fixtures"
PDF = "02_schedule_B.pdf"


class SynthOther(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.truth = json.loads((FIX / "synth_v1" / "truth.json").read_text())["docs"][PDF]
        cls.res = sch_b.parse(FIX / "synth_v1" / PDF)
        cls.c = db.connect(":memory:")
        doc_id = db.insert_document(cls.c, sha256="x", rel_path=PDF, role="SCHEDULE_B")
        cls.st = sch_b.store(cls.c, cls.c.execute("SELECT * FROM document WHERE id=?", (doc_id,)).fetchone(), cls.res)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()

    def facts(self, entity, attribute):
        return [f for f in db.facts_for(self.c, entity=entity, attribute=attribute)]

    def test_project_limits_length_lanes_row(self):
        p = self.truth["params"]
        val = lambda e, a: [f["value"] for f in self.facts(e, a)]
        self.assertEqual(val("project", "start_m"), [str(p["start_m"])])
        self.assertEqual(val("project", "end_m"), [str(p["end_m"])])
        self.assertEqual(val("project", "length_m"), [str(int(p["length_km"] * 1000))])
        self.assertEqual(val("param", "lanes"), ["4"])
        self.assertEqual(val("row_width", "width_m"), [str(p["row_m"])])
        self.assertEqual(val("row_width", "reference"), ["SCHEDULE_A"])
        f = self.facts("project", "start_m")[0]
        self.assertEqual((f["page"], f["source_role"]), (2, "SCHEDULE_B"))

    def test_service_roads(self):
        got = [r for r in self.res["ranges"] if r["kind"] == "service_road"]
        want = self.truth["service_roads"]
        self.assertEqual(len(got), len(want))
        for g, w in zip(got, want):
            self.assertEqual((g["from_m"], g["to_m"]), (w["from_m"], w["to_m"]))        # reversed row kept (D06)
            self.assertEqual((g["length_lhs_m"], g["length_rhs_m"], g["length_m"]), (w["lhs_m"], w["rhs_m"], w["total_m"]))
            self.assertEqual((g["width_m"], g["tcs"], g["side"]), (w["width_m"], w["tcs"], "BHS"))
        tot = self.facts("service_road", "stated_total_m")
        self.assertEqual([float(f["value"]) for f in tot], [self.truth["service_road_total_m"]])  # D05: 8500 vs rows 8400

    def test_tcs_rows_and_legend(self):
        got = [r for r in self.res["ranges"] if r["kind"] == "tcs_row"]
        want = self.truth["tcs_rows"]
        self.assertEqual([(g["from_m"], g["to_m"], g["length_m"], g["tcs"]) for g in got],
                         [(w["from_m"], w["to_m"], w["length_m"], w["tcs"]) for w in want])
        legend = {f["key_struct"]: f["value"] for f in self.facts("tcs_type", "description")}
        self.assertEqual(sorted(legend), ["TCS-1", "TCS-2", "TCS-3", "TCS-4"])
        self.assertIn("Built-up", legend["TCS-3"])
        sr = {f["key_struct"]: float(f["value"]) for f in self.facts("tcs_type", "service_road_width_m")}
        self.assertEqual(sr, {"TCS-3": 7.0})

    def test_junctions(self):
        got = {r["chainage_m"]: r for r in self.res["junctions"]}
        want = {j["chainage_m"]: j for j in self.truth["junctions"]}
        self.assertEqual(sorted(got), sorted(want))
        for ch, w in want.items():
            self.assertEqual(got[ch]["type"], w["type"])
        self.assertEqual(len(self.facts("junction", "chainage_m")), 5)

    def test_no_facilities_in_this_sch_b(self):
        self.assertEqual(self.facts("facility", "type"), [])            # bus bays etc. live in Sch C here

    def test_kinds_and_totals_helpers(self):
        self.assertTrue(sch_b.is_total_row(["Total", "", "8500"]))
        self.assertTrue(sch_b.is_data_row(["1", "16+270", "16+770"]))
        self.assertFalse(sch_b.is_data_row(["Nil", ""]))
        self.assertEqual(sch_b.section_kind(["(b) Connecting Road"]), "connecting_road")
        self.assertEqual(sch_b.section_kind(["D. Pedestrian Guard Rail in Sections with Service Roads:"]), "other")
        self.assertEqual(sch_b.section_kind(["2.3.4 Greenfield Bypass:"]), "bypass")

    def test_probe(self):
        out = io.StringIO()
        with redirect_stdout(out):
            rc = agg.main(["sch_b_other", "--sample", str(FIX / "synth_v1"), "--expect", "project_limits_found==1",
                           "--expect", "range_rows_parsed_pct>=95", "--expect", "stated_totals>=1",
                           "--expect", "junctions==5", "--expect", "tcs_types==4"])
        self.assertEqual(rc, 0, out.getvalue())


if __name__ == "__main__":
    unittest.main()
