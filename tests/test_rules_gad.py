"""T-52 GAD rules (C04-GAD, C03-GAD, C30-GAD): planted GAD defects of synth_v1 found, 0 findings on synth_clean."""
import json, unittest
from pathlib import Path

from tests._rulefix import Pkg, fixture_copy, keys, run

FIX = Path(__file__).resolve().parent / "fixtures"
MINE = ["C04-GAD", "C03-GAD", "C30-GAD"]
EXPECT = {"D20": ("C04-GAD", "span_arrangement:MJB@14250"), "D21": ("C04-GAD", "structure_width:MNB@12180"),
          "D22": ("C04-GAD", "vertical_clearance:LVUP@19060"), "D23": ("C03-GAD", "structure_missing:SVUP@24380"),
          "D24": ("C03-GAD", "structure_missing:MNB@28450")}


def found(name):
    c, r = fixture_copy(name)
    out = run(c, r, *MINE)
    return {(f["rule_id"], f["fingerprint"].split("|")[1]): f for f in out.get("FINDING", [])}, out


class SynthTest(unittest.TestCase):
    def test_planted_found(self):
        planted = {d["id"] for d in json.loads((FIX / "synth_v1" / "planted.json").read_text()) if d["family"] == "GAD"}
        self.assertEqual(planted, set(EXPECT))
        f, out = found("synth_v1")
        for pid, k in EXPECT.items():
            with self.subTest(pid):
                self.assertIn(k, f)
        self.assertEqual(len(f), len(EXPECT))           # no consequential duplicates (D20 length follows the spans)
        self.assertTrue(all(r["severity"] != "Critical" for r in f.values()))
        skew_nv = [r for r in out["NOT_VERIFIABLE"] if "skew:" in r["fingerprint"]]
        self.assertTrue(skew_nv and all("single_token" in r["message"] for r in skew_nv))

    def test_clean(self):
        self.assertEqual(sorted(found("synth_clean")[0]), [])


class UnitTest(unittest.TestCase):
    def test_gad_clearance_below_code_when_sch_b_silent(self):
        p = Pkg()
        for role, vc in (("SCHEDULE_B", None), ("GAD", 5.0)):
            for a, v in (("type", "VUP"), ("type_family", "underpass"), ("span_arrangement", "1x20")):
                p.fact(role, "structure", a, v, chainage_m=12450, struct="VUP@12450")
            if vc:
                p.fact(role, "structure", "vertical_clearance_m", vc, chainage_m=12450, struct="VUP@12450")
        out = run(p.c, p.run, "C30-GAD")
        self.assertEqual(keys(out), ["vertical_clearance:VUP@12450:gad"])
        self.assertIn("R043", out["FINDING"][0]["required_value"])

    def test_no_gad_document(self):
        p = Pkg()
        p.fact("SCHEDULE_B", "structure", "type", "VUP", chainage_m=12450, struct="VUP@12450")
        out = run(p.c, p.run, "C03-GAD")
        self.assertIn("missing input", out["NOT_VERIFIABLE"][0]["message"])


if __name__ == "__main__":
    unittest.main()
