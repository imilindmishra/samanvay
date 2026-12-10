"""T-48: quantity re-derivation from TCS widths x lengths x crust vs estimate, with Rs impact (C27)."""
import unittest

from tests._rulefix import Pkg, fixture_copy, keys, run


def package(bc_qty=22800.0, extra_line=False, ps_agreement=1.0, confirm=True):
    """30 km of TCS-1 (2 x (7.0 + 2.5) m), BC 40 mm: re-derived 30000 x 19 x 0.04 = 22,800 cum."""
    p = Pkg()
    p.fact("TCS_SCHEDULE", "tcs_type", "rows_length_m", 30000, struct="TCS-1")
    p.fact("TCS_DRAWINGS", "tcs_type", "carriageway_m", 7.0, struct="TCS-1", page=2, agreement=1.0)
    p.fact("TCS_DRAWINGS", "tcs_type", "paved_shoulder_m", 2.5, struct="TCS-1", page=2, agreement=ps_agreement)
    p.fact("TCS_DRAWINGS", "tcs_type", "median_m", 5.0, struct="TCS-1", page=2, agreement=0.0)
    p.fact("PAVEMENT_REPORT", "param", "crust_bc_mm", 40, page=3)
    if confirm:
        p.fact("MAIN_REPORT", "param", "crust_bc_mm", 40, page=7)
    rows = [("Abs-MCW!R11", "Bituminous Concrete (BC) 40 mm", "cum", bc_qty, 12500)]
    if extra_line:
        rows.append(("Abs-MCW(Wid)!R35", "Bituminous Concrete Grading-II", "cum", 9000, 12500))
    rows.append(("Abs-SR!R5", "Bituminous concrete for service road", "cum", 5000, 12500))
    for key, desc, unit, qty, rate in rows:
        for att, v in (("description", desc), ("unit", unit), ("qty", qty), ("rate", rate), ("amount", qty * rate)):
            p.fact("COST_ESTIMATE", "boq_item", att, v, struct=key, sheet=key.split("!")[0])
    return p


class SynthPackages(unittest.TestCase):
    def test_synthetic_quantities_agree(self):
        for name in ("synth_v1", "synth_clean"):
            c, r = fixture_copy(name)
            out = run(c, r, "C27")
            self.assertEqual(keys(out), [], name)
            self.assertEqual(keys(out, "PASS"), ["quantity:bc", "quantity:dbm"], name)


class Logic(unittest.TestCase):
    def test_within_tolerance_passes(self):
        p = package(bc_qty=22800 * 1.015)
        self.assertEqual(keys(run(p.c, p.run, "C27"), "PASS"), ["quantity:bc"])

    def test_excess_quantity_priced(self):
        p = package(bc_qty=24000)
        out = run(p.c, p.run, "C27")
        self.assertEqual(keys(out), ["quantity:bc"])
        f = out["FINDING"][0]
        self.assertIn("Rs +15,000,000", f["message"])            # (24000 - 22800) cum x Rs 12,500
        self.assertEqual(f["severity"], "Major")                 # one line, verified widths, thickness confirmed
        sides = {r[0] for r in p.c.execute("SELECT side FROM evidence WHERE finding_id=?", (f["id"],))}
        self.assertEqual(sides, {"estimate", "tcs"})

    def test_unconfirmed_thickness_is_advisory(self):
        p = package(bc_qty=24000, confirm=False)
        self.assertEqual(run(p.c, p.run, "C27")["FINDING"][0]["severity"], "Advisory")

    def test_ambiguous_mapping_abstains(self):
        p = package(bc_qty=24000, extra_line=True)
        out = run(p.c, p.run, "C27")
        self.assertEqual(keys(out), [])
        self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["quantity:bc"])

    def test_unverified_width_abstains(self):
        p = package(bc_qty=24000, ps_agreement=0.0)
        out = run(p.c, p.run, "C27")
        self.assertEqual(keys(out), [])
        self.assertIn("TCS-1", out["NOT_VERIFIABLE"][0]["message"])


if __name__ == "__main__":
    unittest.main()
