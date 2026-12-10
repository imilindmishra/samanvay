"""T-22: cross-document consistency rules C07 C08 C19 C20 C36."""
import unittest

from samanvay.rules.consistency import matrix
from tests._rulefix import Pkg, fixture_copy, keys, run

RULES = ("C07", "C08", "C19", "C20", "C36")


class SynthPackages(unittest.TestCase):
    def test_planted_defects_found(self):
        c, r = fixture_copy("synth_v1")
        out = run(c, r, *RULES)
        self.assertEqual(keys(out), ["cost:tpc@MAIN_REPORT", "design_speed:design_speed@MAIN_REPORT",  # D34 D33
                                     "facility:bus_bay@COST_ESTIMATE", "junction:count@COST_ESTIMATE"])  # D35 D36
        tpc = [f for f in out["FINDING"] if f["rule_id"] == "C07"][0]
        sides = {s for (s,) in c.execute("SELECT side FROM evidence WHERE finding_id=?", (tpc["id"],))}
        self.assertEqual(sides, {"A", "B"})
        self.assertIn("360.45", tpc["observed_value"])
        self.assertIn("RECAP!C16", tpc["required_value"])

    def test_clean_package_no_findings(self):
        c, r = fixture_copy("synth_clean")
        out = run(c, r, *RULES)
        self.assertEqual(keys(out), [])
        self.assertGreater(len(out.get("PASS", [])), 10)


class Logic(unittest.TestCase):
    def test_cost_rounding_and_two_recaps(self):
        p = Pkg()
        p.fact("COST_ESTIMATE", "param", "tpc_cr", "347.946718", sheet="RECAP (EPC)", cell="C41")
        p.fact("COST_ESTIMATE", "param", "tpc_cr", "360.12", sheet="RECAP (HAM)", cell="C45")
        p.fact("COST_ESTIMATE", "param", "civil_cost_cr", "294.8701", sheet="RECAP (EPC)", cell="C21")
        p.fact("MAIN_REPORT", "param", "tpc_cr", "360.12", page=3)      # equals the HAM recap
        p.fact("MAIN_REPORT", "param", "civil_cost_cr", "294.87", page=3)  # printed to 2 decimals
        p.fact("PATSC_PPT", "param", "civil_cost_cr", "294.80", page=5)    # 7 lakh off
        out = run(p.c, p.run, "C07")
        self.assertEqual(keys(out), ["cost:civil_cost@PATSC_PPT"])
        self.assertEqual(sorted(keys(out, "PASS")), ["cost:civil_cost@MAIN_REPORT", "cost:tpc@MAIN_REPORT"])

    def test_parameters_any_value_matches_and_existing_ignored(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "design_speed_kmph", "100", unit="km/h", page=1)
        p.fact("MAIN_REPORT", "param", "design_speed_kmph", "100", page=2)
        p.fact("MAIN_REPORT", "param", "design_speed_kmph", "80", page=2, text="minimum design speed 80 km/h")
        p.fact("SCHEDULE_B", "param", "lanes", "4", page=1)
        p.fact("PATSC_PPT", "param", "lanes", "2", page=9, text="Existing Carriageway | 2 lane")
        p.fact("SCHEDULE_D", "param", "median_m", "5.0", page=1)
        p.fact("MAIN_REPORT", "param", "median_m", "4.5", page=2)
        out = run(p.c, p.run, "C08")
        self.assertEqual(keys(out), ["project_param:median@MAIN_REPORT"])
        self.assertIn("design_speed:design_speed@MAIN_REPORT", keys(out, "PASS"))
        m = matrix(p.c, p.run)
        self.assertEqual(sorted(m["design_speed:design_speed"]["documents"]), ["MAIN_REPORT", "SCHEDULE_D"])

    def test_facilities_ranges_and_counts(self):
        p = Pkg()
        p.fact("SCHEDULE_B", "facility", "type", "truck_lay_bye", chainage_m=141600, text="19 | 141+600 | 142+050 | 450")
        for ch in (141800, 144900):
            p.fact("SCHEDULE_C", "facility", "type", "truck_layby", chainage_m=ch, struct=f"TRUCK_LAYBY@{ch}",
                   text=f"{ch}")
        p.fact("SCHEDULE_C", "facility", "type", "bus_bay", chainage_m=12000, struct="BUS_BAY@12000", text="a")
        for a, v in (("description", "Truck lay-bye"), ("unit", "Nos"), ("qty", "2")):
            p.fact("COST_ESTIMATE", "boq_item", a, v, struct="Abs!R5", sheet="Abs", cell="B5")
        out = run(p.c, p.run, "C19")
        self.assertEqual(keys(out), ["facility:truck_layby@144900"])  # 141+800 lies in Sch B's 141+600-142+050
        self.assertIn("facility:truck_layby@COST_ESTIMATE", keys(out, "PASS"))
        self.assertIn("facility:bus_bay@COST_ESTIMATE", keys(out, "NOT_VERIFIABLE"))  # no estimate line: abstain

    def test_junctions_and_traffic(self):
        p = Pkg()
        for ch in (11850, 17300):
            p.fact("SCHEDULE_B", "junction", "chainage_m", ch, chainage_m=ch)
        p.fact("PLAN_PROFILE", "junction", "chainage_m", 11870, chainage_m=11870)
        out = run(p.c, p.run, "C20")
        self.assertEqual(keys(out), ["junction:SCHEDULE_B@17300"])
        p.fact("TRAFFIC_REPORT", "param", "growth_rate_pct", "5.0")
        p.fact("MAIN_REPORT", "param", "growth_rate_pct", "6.5")
        self.assertEqual(keys(run(p.c, p.run, "C36")), ["traffic:growth_rate@MAIN_REPORT"])

class EveryMention(unittest.TestCase):
    def test_second_cost_in_same_document_is_flagged(self):
        p = Pkg()
        p.fact("COST_ESTIMATE", "param", "civil_cost_cr", "790.079591", sheet="RECAP (HAM)", cell="C21")
        p.fact("MAIN_REPORT", "param", "civil_cost_cr", "790.08", page=58)
        p.fact("MAIN_REPORT", "param", "civil_cost_cr", "790.1524", page=51)   # the other mention disagrees
        p.fact("COST_ESTIMATE", "param", "tpc_cr", "1252.581037", sheet="RECAP (HAM)", cell="C45")
        out = run(p.c, p.run, "C07")
        self.assertEqual(keys(out), ["cost:civil_cost@MAIN_REPORT"])
        self.assertIn("790.1524", out["FINDING"][0]["message"])

    def test_design_speed_by_qualifier(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "design_speed_kmph", "80", page=4, text="design speed is restricted at 80 kmph")
        p.fact("SCHEDULE_B", "param", "design_speed_kmph", "100", page=4, text="designed for a design speed of 100 kmph")
        p.fact("MAIN_REPORT", "param", "design_speed_kmph", "80", page=26, text="3 Design Speed 80-100 kmph")
        p.fact("MAIN_REPORT", "param", "design_speed_kmph", "80", page=27, text="design speed of at least 80 kmph and")
        out = run(p.c, p.run, "C08")
        self.assertEqual(keys(out), [])                      # ruling 100 and minimum 80 agree; no cross-comparison
        p.fact("PATSC_PPT", "param", "design_speed_kmph", "60", page=3, text="Minimum design speed 60 km/h")
        p.fact("PATSC_PPT", "param", "design_speed_kmph", "120", page=3, text="Design speed 120 km/h")
        out = run(p.c, p.run, "C08")
        self.assertEqual(sorted(f["message"].split(" in ")[0] for f in out["FINDING"]),
                         ["Design speed 120", "Design speed 60"])

    def test_traffic_count_copy_error_but_not_other_sections(self):
        p = Pkg()
        p.fact("TRAFFIC_REPORT", "param", "aadt_veh", "13794", page=12)
        p.fact("TRAFFIC_REPORT", "param", "aadt_veh", "9360", page=12)
        p.fact("PATSC_PPT", "param", "aadt_veh", "13796", page=8)    # 2 vehicles off: a copying error
        p.fact("PATSC_PPT", "param", "aadt_veh", "5120", page=8)     # another section, not a copy of either
        out = run(p.c, p.run, "C36")
        self.assertEqual(keys(out), ["traffic:aadt_veh@PATSC_PPT"])
        self.assertIn("13,796", out["FINDING"][0]["message"])
        self.assertEqual(len(out["FINDING"]), 1)


if __name__ == "__main__":
    unittest.main()
