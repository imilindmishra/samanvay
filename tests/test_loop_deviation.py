"""Schedule D width deviations are checked against the value the deviation itself permits (C15, C17)."""
import unittest

from samanvay import db
from samanvay.extract import sch_cd
from samanvay.tables import Table
from tests._rulefix import Pkg, keys, run

PS = "cross_section_width:TCS-1:paved_shoulder"


def sch_d(p, desc, item="Paved Shoulder", clause="2.6"):
    """Run the Sch D deviation-table reader on one synthetic row, into package p."""
    raw = [["Sl", "Item", "Clause", "Description of deviation"], ["1", item, clause, desc]]
    t = Table(page=5, bbox=(0, 0, 500, 100), raw=raw, row_bboxes=[(0, 0, 500, 50), (0, 50, 500, 100)],
              header=raw[0], header_rows=1)
    t.heading = "Deviations"
    st = {k: 0 for k in ("deviation_rows", "deviations", "deviation_refs", "facts", "params", "d1_rows")}
    sch_cd.sch_d_tables(p.c, {"id": p.doc("SCHEDULE_D"), "role": "SCHEDULE_D"}, [t], st)


def c15(desc, tcs_width):
    p = Pkg()
    p.fact("TCS_DRAWINGS", "tcs_type", "paved_shoulder_m", tcs_width, struct="TCS-1", page=2, agreement=1)
    sch_d(p, desc)
    return run(p.c, p.run, "C15")


class Parse(unittest.TestCase):
    def test_permitted_widths(self):
        f = sch_cd.permitted_widths
        self.assertEqual(f("Paved shoulder reduced from 2.5 m to 1.5 m"), {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder of 1.5 m instead of 2.5 m"), {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder 1.5 m provided and earthen shoulder 1000 mm adopted"),
                         {"paved_shoulder_m": 1.5, "earthen_shoulder_m": 1.0})
        self.assertEqual(f("Paved shoulder 1.5 m and earthen shoulder 1000 mm"), {})    # bare widths: no cue
        self.assertEqual(f("1.5 m wide paved shoulder in built-up stretches"), {})
        self.assertEqual(f("Width of paved shoulder reduced in built-up stretches"), {})
        self.assertEqual(f("Paved shoulder as against 2.5 m"), {})      # only the standard value: no permitted value

    def test_standard_value_never_taken(self):
        f = sch_cd.permitted_widths
        # proposed value when a cue ties it to the proposed side, otherwise no value; never the standard 2.5
        self.assertEqual(f("Paved shoulder: Standard 2.5 m, Proposed 1.5 m"), {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder width 2.5 m (standard) / 1.5 m (proposed)"), {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder 1.5 m provided against 2.5 m required"), {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder 2.5 m required as per IRC; 1.5 m provided"), {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder width varies from 1.5 m to 2.5 m"), {})      # a range
        self.assertEqual(f("Paved shoulder 2.5 m 1.5 m"), {})                           # two widths, no cue
        # the whole entry is read across sentences / ';', and the proposed cue is still required
        self.assertEqual(f("As per IRC:SP:84 paved shoulder width is 2.5 m. However 1.5 m has been provided"),
                         {"paved_shoulder_m": 1.5})
        self.assertEqual(f("Paved shoulder 2.5 m as per Manual; 1.5 m adopted"), {"paved_shoulder_m": 1.5})
        for desc in ("2.5 m paved shoulder reduced", "Paved shoulder width 2.50m is reduced", "Paved shoulder width 1.5 m",
                     "ROW 60 m as per manual; 45 m available", "Land acquisition for 60 m ROW not possible",
                     "Paved shoulder from 2.5 m to 1.5 m"):
            with self.subTest(desc):
                self.assertEqual(f(desc), {})

    def test_limits_and_negations_abstain(self):
        for desc in ("Paved shoulder width below 2.0 m in TCS-1", "Paved shoulder of 2.0 m not provided in TCS-1",
                     "Paved shoulder width less than 2.0 m", "Paved shoulder up to 2.0 m provided",
                     "Paved shoulder of 2.0 m cannot be provided", "Paved shoulder of 2.0 m deleted",
                     "Right of way of 45 m as per Manual could not be acquired at 22+000; existing ROW retained"):
            with self.subTest(desc):
                self.assertEqual(sch_cd.permitted_widths(desc), {})

    def test_value_stored_with_deviation(self):
        p = Pkg()
        sch_d(p, "Paved shoulder width reduced to 1.5 m in TCS-1")
        dv = db.facts_for(p.c, "deviation_value")
        self.assertEqual([(f["attribute"], float(f["value"]), f["unit"]) for f in dv], [("paved_shoulder_m", 1.5, "m")])
        dev = db.facts_for(p.c, "deviation")[0]
        self.assertEqual(dev["attribute"], "cross_section:TCS-1")
        self.assertEqual(dv[0]["extract_id"], dev["extract_id"])


class C15Deviation(unittest.TestCase):
    def test_below_permitted_is_advisory_finding(self):
        out = c15("Paved shoulder width reduced to 1.5 m in TCS-1", "1.0")
        self.assertIn(PS, keys(out))
        f = next(r for r in out["FINDING"] if PS in r["fingerprint"])
        self.assertRegex(f["message"], r"below the 1.5 m the Schedule D deviation.* appears to permit")
        self.assertEqual(f["severity"], "Advisory")   # value read from free text: the officer checks it

    def test_equal_to_permitted_passes(self):
        out = c15("Paved shoulder width reduced to 1.5 m in TCS-1", "1.5")
        self.assertNotIn(PS, keys(out))
        r = next(r for r in out["PASS"] if PS in r["fingerprint"])
        self.assertIn("equals the 1.5 m the deviation permits", r["message"])

    def test_deviation_without_value_passes_with_note(self):
        out = c15("Paved shoulder width reduced in TCS-1", "1.0")
        self.assertNotIn(PS, keys(out))
        r = next(r for r in out["PASS"] if PS in r["fingerprint"])
        self.assertIn("states no value", r["message"])

    def test_probe_phrases_no_false_finding_at_proposed_width(self):
        for desc in ("Paved shoulder in TCS-1: Standard 2.5 m, Proposed 1.5 m",
                     "Paved shoulder in TCS-1 2.5 m required as per IRC; 1.5 m provided",
                     "Paved shoulder width in TCS-1 2.5 m (standard) / 1.5 m (proposed)",
                     "Paved shoulder width in TCS-1 varies from 1.5 m to 2.5 m"):
            with self.subTest(desc):
                self.assertNotIn(PS, keys(c15(desc, "1.5")))

    def test_permitted_value_at_code_minimum_is_no_value(self):
        out = c15("Paved shoulder width 2.5 m provided in TCS-1", "1.0")   # 2.5 = IRC minimum: not a reduced width
        self.assertNotIn(PS, keys(out))
        r = next(r for r in out["PASS"] if PS in r["fingerprint"])
        self.assertIn("states no value", r["message"])
        self.assertIn("not below the IRC minimum", r["message"])

    def test_below_limit_passes_with_note(self):
        out = c15("Paved shoulder width below 2.0 m in TCS-1", "1.0")
        self.assertNotIn(PS, keys(out))
        r = next(r for r in out["PASS"] if PS in r["fingerprint"])
        self.assertIn("states no value", r["message"])

    def test_whole_project_deviation_value_not_reconverted_by_engine(self):
        out = c15("Paved shoulder width reduced to 1.5 m throughout", "1.0")   # no TCS, no chainage
        self.assertIn(PS, keys(out))


class C17Deviation(unittest.TestCase):
    def pkg(self, desc, row):
        p = Pkg()
        p.fact("SCHEDULE_A", "existing_row", "proposed_row_m", row, chainage_m=22000)
        sch_d(p, desc, item="Right of Way", clause="2.3")
        return run(p.c, p.run, "C17")

    def test_row_below_permitted_found(self):
        out = self.pkg("Right of way restricted to 45 m at 22+000", "40")
        self.assertEqual(keys(out), ["row_width:SCHEDULE_A@22000"])

    def test_row_at_permitted_passes(self):
        self.assertEqual(keys(self.pkg("Right of way restricted to 45 m at 22+000", "45")), [])

    def test_row_negation_passes_with_note(self):
        out = self.pkg("Right of way of 45 m as per Manual could not be acquired at 22+000; existing ROW retained", "40")
        self.assertEqual(keys(out), [])
        self.assertIn("states no value", out["PASS"][0]["message"])


if __name__ == "__main__":
    unittest.main()
