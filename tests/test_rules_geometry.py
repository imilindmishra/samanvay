"""T-24 geometry rules (C09 C10 C11 C12 C15 C17 C13 C35): planted defects of synth_v1 found, 0 on synth_clean."""
import json, unittest
from pathlib import Path

from tests._rulefix import Pkg, fixture_copy, keys, run

FIX = Path(__file__).resolve().parent / "fixtures"
MINE = ["C09", "C10", "C11", "C12", "C15", "C17", "C13", "C35"]
EXPECT = {"D18": ("C17", "row_width:SCHEDULE_A@22000"), "D19": ("C15", "cross_section_width:TCS-2:paved_shoulder"),
          "D25": ("C09", "curve_radius:HC@23419"), "D26": ("C10", "speed_restricted_curve:D1@31100"),
          "D27": ("C11", "superelevation:HC@28932"), "D28": ("C12", "gradient:G@22000")}


def found(name):
    c, r = fixture_copy(name)
    out = run(c, r, *MINE)
    return {(f["rule_id"], f["fingerprint"].split("|")[1]): f for f in out.get("FINDING", [])}


class SynthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = found("synth_v1")

    def test_planted_found(self):
        planted = {d["id"] for d in json.loads((FIX / "synth_v1" / "planted.json").read_text())
                   if d["expected_rule"] in MINE}
        self.assertEqual(planted, set(EXPECT))
        for pid, k in EXPECT.items():
            with self.subTest(pid):
                self.assertIn(k, self.f)

    def test_severity_and_deviation(self):
        self.assertEqual(self.f[EXPECT["D25"]]["severity"], "Critical")
        self.assertIn("R026", self.f[EXPECT["D25"]]["required_value"])
        # the synthetic Schedule D defers cross sections to Schedule B only in general (cl 2.10): Advisory
        self.assertEqual(self.f[EXPECT["D19"]]["severity"], "Advisory")
        self.assertIn("does not list", self.f[EXPECT["D19"]]["message"])
        self.assertNotIn(("C09", "curve_radius:HC@31271"), self.f)    # R 360 m listed in Sch D -> PASS

    def test_clean(self):
        self.assertEqual(sorted(found("synth_clean")), [])


def curve(p, role, key, ch, **vals):
    for a, v in vals.items():
        p.fact(role, "curve", a, v, chainage_m=ch, struct=key)


class UnitTest(unittest.TestCase):
    def test_terrain_missing_abstains(self):
        p = Pkg()
        curve(p, "CURVE_REPORT", "HC@1000", 1000, radius_m=200)
        out = run(p.c, p.run, "C09")
        self.assertIn("terrain", out["NOT_VERIFIABLE"][0]["message"])

    def test_kmz_never_critical_and_pp_single_token(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "terrain", "Plain / Rolling")
        curve(p, "ALIGNMENT_KMZ", "KMZ-C1", 5000, radius_m=200, start_m=4900, end_m=5100)
        curve(p, "PLAN_PROFILE", "HIP@9000", 9000, radius_m=200, not_verifiable="radius_m:single_token")
        out = run(p.c, p.run, "C09")
        self.assertEqual([r["severity"] for r in out["FINDING"]], ["Major"])
        self.assertIn("single_token", out["NOT_VERIFIABLE"][0]["message"])

    def test_curve_below_ruling_not_in_d1(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "param", "terrain", "Plain")
        curve(p, "CURVE_REPORT", "HC@1000", 1000, radius_m=300, design_speed_kmph=80, start_m=1000, end_m=1200)
        self.assertEqual(keys(run(p.c, p.run, "C10")), ["speed_restricted_curve:HC@1000"])


if __name__ == "__main__":
    unittest.main()
