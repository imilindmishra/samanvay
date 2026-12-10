"""T-23: estimate arithmetic (C06) and BOQ duplicates / units (C24-BOQ)."""
import unittest

from tests._rulefix import Pkg, fixture_copy, keys, run


def line(p, sheet, row, desc, qty, rate, amount, unit="cum", formula=True):
    k = f"{sheet}!R{row}"
    ids = {}
    for a, v, col in (("description", desc, "D"), ("unit", unit, "C"), ("qty", qty, "B"), ("rate", rate, "E"),
                      ("amount", amount, "G")):
        if v is not None:
            ids[a] = p.fact("COST_ESTIMATE", "boq_item", a, str(v), struct=k, sheet=sheet, cell=f"{col}{row}")
    if formula:
        p.fact("COST_ESTIMATE", "boq_item", "amount_formula", f"=E{row}*B{row}", struct=k, sheet=sheet, cell=f"G{row}")
    return ids


class SynthPackages(unittest.TestCase):
    def test_planted_defects_found(self):
        c, r = fixture_copy("synth_v1")
        out = run(c, r, "C06", "C24-BOQ")
        self.assertEqual(keys(out), ["arithmetic:Abs-MCW!G11",           # D29 hard-coded amount, 6% over
                                     "arithmetic:Grade Separator!K10",   # D31 SUM omits the last row
                                     "arithmetic:RECAP!errors",          # D30 #REF!
                                     "boq_duplicate:Abs-MCW!R13"])       # D32 tack coat twice
        over = [f for f in out["FINDING"] if "G11" in f["fingerprint"]][0]
        cells = {x for (x,) in c.execute("SELECT x.cell FROM evidence ev JOIN fact f ON f.id=ev.fact_id JOIN extract x"
                                         " ON x.id=f.extract_id WHERE ev.finding_id=?", (over["id"],))}
        self.assertTrue({"G11", "G10"} <= cells)  # the constant and a formula sibling
        sub = [f for f in out["FINDING"] if "K10" in f["fingerprint"]][0]
        self.assertIn("K9", sub["message"])

    def test_clean_package_no_findings(self):
        c, r = fixture_copy("synth_clean")
        out = run(c, r, "C06", "C24-BOQ")
        self.assertEqual(keys(out), [])
        self.assertEqual(len(out["PASS"]), 2)


class Logic(unittest.TestCase):
    def test_qty_rate_amount_and_tpc_share(self):
        p = Pkg()
        line(p, "Abs", 5, "Earthwork", 100, 250, 25000)            # ok
        line(p, "Abs", 6, "GSB", 10, 1250, 15300, formula=False)   # 12500 expected, not a digit swap
        line(p, "Abs", 7, "WMM", 10, 1234, 12430)                  # 12340 expected: transposed digits
        line(p, "Abs", 8, "Paint", 1000, 650, 65000)               # rate per 10 units, amount is a formula: ok
        p.fact("COST_ESTIMATE", "param", "tpc_cr", "0.01", sheet="RECAP", cell="C9")  # Rs 1 lakh TPC
        out = run(p.c, p.run, "C06")
        self.assertEqual(keys(out), ["arithmetic:Abs!G6", "arithmetic:Abs!G7"])
        f6, f7 = sorted(out["FINDING"], key=lambda f: f["fingerprint"])
        self.assertEqual(f6["severity"], "Critical")  # 2,800 of 1,00,000 = 2.8% > 1%
        self.assertNotIn("transposed", f6["message"])
        self.assertIn("transposed", f7["message"])
        self.assertEqual(f7["severity"], "Major")     # 90 of 1,00,000

    def test_errors_grouped_per_sheet_with_root_cells(self):
        p = Pkg()
        p.fact("COST_ESTIMATE", "xl_cell", "cached_error", "#REF!", struct="Abs!G5", sheet="Abs", cell="G5",
               text="=E5*#REF!")
        p.fact("COST_ESTIMATE", "xl_cell", "cached_error", "#REF!", struct="Abs!G9", sheet="Abs", cell="G9",
               text="=SUM(G5:G8)")
        out = run(p.c, p.run, "C06")
        self.assertEqual(keys(out), ["arithmetic:Abs!errors"])
        self.assertIn("2 formula cell(s)", out["FINDING"][0]["message"])
        self.assertIn("1 where the error starts", out["FINDING"][0]["message"])

    def test_recap_rollup(self):
        p = Pkg()
        for row, amt in ((6, 100e7), (7, 50e7)):
            p.fact("COST_ESTIMATE", "abstract_line", "amount", str(amt), struct=f"RECAP!R{row}", sheet="RECAP",
                   cell=f"C{row}")
        p.fact("COST_ESTIMATE", "param", "civil_cost_cr", "160", sheet="RECAP", cell="C10")  # 150 expected
        p.fact("COST_ESTIMATE", "param", "tpc_cr", "160", sheet="RECAP", cell="C12")
        out = run(p.c, p.run, "C06")
        self.assertEqual(keys(out), ["arithmetic:RECAP!C10"])
        self.assertEqual(out["FINDING"][0]["severity"], "Critical")

    def test_duplicates_and_units(self):
        p = Pkg()
        line(p, "Abs-A", 5, "Tack coat", 100, 22, 2200, unit="sqm")
        line(p, "Abs-A", 6, "Tack coat", 100, 22, 2200, unit="sqm")
        line(p, "Abs-B", 5, "Tack coat", 50, 22, 1100, unit="Sq.m")   # same unit spelt differently
        line(p, "Abs-B", 6, "Prime coat", 50, 30, 1500, unit="cum")
        line(p, "Abs-C", 6, "Prime coat", 50, 30, 1500, unit="sqmt")  # another sheet: not a duplicate, but unit
        out = run(p.c, p.run, "C24-BOQ")
        self.assertEqual(keys(out), ["boq_duplicate:Abs-A!R6", "boq_duplicate:unit@prime coat"])


if __name__ == "__main__":
    unittest.main()
