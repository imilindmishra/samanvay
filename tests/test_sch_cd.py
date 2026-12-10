import unittest

from samanvay.extract import sch_cd
from samanvay.rules.engine import DEVIATION_TOL_M
from tests._schedfix import rows, run


class SchCTest(unittest.TestCase):
    def test_facilities(self):
        c, st, truth = run(sch_cd, "03_schedule_C.pdf", "SCHEDULE_C")
        self.assertEqual(st["facility_rows_parsed_pct"], 100.0)
        got = {(r["type"], r["_ch"]): r for r in rows(c, "facility")}
        for k, typ in (("bus_bays", "bus_bay"), ("truck_laybyes", "truck_layby"), ("toll_plazas", "toll_plaza")):
            for f in truth[k]:
                r = got[(typ, f["chainage_m"])]
                if "side" in f:
                    self.assertEqual(r["side"], f["side"])
                if "lanes" in f:
                    self.assertEqual(float(r["lanes"]), f["lanes"])
        lights = sorted((int(r["from_m"]), int(r["to_m"])) for r in got.values() if r["type"] == "lighting")
        self.assertEqual(lights, [(l["from_m"], l["to_m"]) for l in truth["lighting"]])


class SchDTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.st, cls.truth = run(sch_cd, "04_schedule_D.pdf", "SCHEDULE_D")

    def test_codes(self):
        from samanvay import db
        got = {f["value"] for f in db.facts_for(self.c, "code", "citation")}
        for code in self.truth["codes"]:
            want = "MoRTH:5th Revision" if code["code"].startswith("MoRTH") else code["code"]
            self.assertIn(want, got)

    def test_params(self):
        got = {k: v for r in rows(self.c, "param") for k, v in r.items() if not k.startswith("_")}
        p = self.truth["params"]
        for k in ("design_speed_kmph", "lane_width_m", "paved_shoulder_m", "row_m", "max_superelevation_pct",
                  "ruling_gradient_pct", "design_msa"):
            self.assertEqual(float(got[k]), float(p[k]), k)

    def test_table_d1(self):
        d1 = rows(self.c, "speed_restriction")
        self.assertEqual(len(d1), len(self.truth["table_d1"]))
        r, t = d1[0], self.truth["table_d1"][0]
        self.assertEqual((int(r["from_m"]), int(r["to_m"]), float(r["speed_kmph"]), float(r["radius_m"])),
                         (t["from_m"], t["to_m"], t["speed_kmph"], t["radius_m"]))

    def test_deviations_match_engine_contract(self):
        from samanvay import db
        devs = db.facts_for(self.c, "deviation")
        self.assertTrue(all(f["source_role"] == "SCHEDULE_D" for f in devs))
        radius = [f["key_chainage_m"] for f in devs if f["attribute"] == "radius"]
        # the whole 31+100..31+420 curve is covered at the engine's +/- tolerance
        for ch in range(31100, 31421, 20):
            self.assertTrue(any(abs(ch - p) <= DEVIATION_TOL_M for p in radius), ch)
        attrs = {f["attribute"] for f in devs}
        self.assertIn("cross_section:TCS-3", attrs)          # scoped, so a TCS-2 width finding is not suppressed
        self.assertNotIn("cross_section", attrs)             # "as specified in Schedule-B" is only a reference
        self.assertEqual(len(rows(self.c, "deviation_ref")), 1)
        self.assertEqual(self.st["deviation_rows"], len(self.truth["deviations"]))

    def test_cover_points(self):
        self.assertEqual(sch_cd.cover_points(1000, 1450), [1000, 1200, 1400, 1450])
        self.assertEqual(sch_cd.cover_points(1000, None), [1000])


if __name__ == "__main__":
    unittest.main()
