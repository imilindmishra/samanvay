"""T-26: pavement chain (C25) and pavement design inputs (C26)."""
import unittest

from tests._rulefix import Pkg, fixture_copy, keys, run


class SynthPackages(unittest.TestCase):
    def test_planted_defects_found(self):
        c, r = fixture_copy("synth_v1")
        out = run(c, r, "C25", "C26")
        self.assertEqual(keys(out), ["pavement_chain:design_msa@PAVEMENT_REPORT",   # D37: 30 vs 50 msa
                                     "pavement_input:design_cbr@PAVEMENT_REPORT"])  # D38: CBR 18 % > 15 % cap
        cbr = [f for f in out["FINDING"] if f["rule_id"] == "C26"][0]
        self.assertIn("R193", cbr["required_value"])
        self.assertEqual(cbr["severity"], "Major")
        # TCS crust read once per sheet: the pavement report's equal value is the second reading, so it passes
        # (loop 2; an unequal report value still abstains: tests/test_loop2_drawings.py)
        self.assertIn("pavement_chain:crust_bc@TCS_DRAWINGS/TCS-1", keys(out, "PASS"))
        self.assertNotIn("pavement_chain:crust_bc@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))

    def test_clean_package_no_findings(self):
        c, r = fixture_copy("synth_clean")
        out = run(c, r, "C25", "C26")
        self.assertEqual(keys(out), [])
        self.assertIn("pavement_chain:design_msa@PAVEMENT_REPORT", keys(out, "PASS"))


class Logic(unittest.TestCase):
    def test_chain_any_value_matches_and_verified_drawing_compared(self):
        p = Pkg()
        p.fact("PAVEMENT_REPORT", "param", "design_msa", 75, page=3, text="75 MSA for main carriageway")
        p.fact("PAVEMENT_REPORT", "param", "design_msa", 20, page=9, text="service road 20 MSA")
        p.fact("MAIN_REPORT", "param", "design_msa", 20, page=1)
        p.fact("PAVEMENT_REPORT", "param", "crust_bc_mm", 40, page=3)
        p.fact("TCS_DRAWINGS", "tcs_type", "crust_bc_mm", 50, page=2, struct="TCS-1", agreement=1.0)
        p.fact("TCS_DRAWINGS", "tcs_type", "crust_bc_mm", 30, page=3, struct="TCS-2", agreement=0.0)
        out = run(p.c, p.run, "C25")
        self.assertEqual(keys(out), ["pavement_chain:crust_bc@TCS_DRAWINGS/TCS-1"])
        self.assertIn("pavement_chain:design_msa@MAIN_REPORT", keys(out, "PASS"))
        self.assertIn("pavement_chain:crust_bc@TCS_DRAWINGS", keys(out, "NOT_VERIFIABLE"))

    def test_inputs_limits(self):
        p = Pkg()
        p.fact("PAVEMENT_REPORT", "param", "design_period_years", 15, page=2)
        p.fact("PAVEMENT_REPORT", "param", "ldf", 0.4, page=4)
        p.fact("PAVEMENT_REPORT", "param", "design_cbr_pct", 4, page=5)
        p.fact("SCHEDULE_D", "param", "lanes", 4, text="Number of Lanes | 4 (divided)")
        p.fact("MAIN_REPORT", "param", "design_period_years", 20, text="existing pavement design period 20 years")
        out = run(p.c, p.run, "C26")
        self.assertEqual(keys(out), ["pavement_input:design_period@PAVEMENT_REPORT",
                                     "pavement_input:ldf@PAVEMENT_REPORT"])
        self.assertIn("pavement_input:effective_cbr", keys(out, "NOT_VERIFIABLE"))  # 450 CVPD applicability

    def test_ldf_abstains_without_configuration(self):
        p = Pkg()
        p.fact("PAVEMENT_REPORT", "param", "ldf", 0.5, page=4)
        out = run(p.c, p.run, "C26")
        self.assertEqual(keys(out), [])
        self.assertIn("pavement_input:ldf", keys(out, "NOT_VERIFIABLE"))


if __name__ == "__main__":
    unittest.main()
