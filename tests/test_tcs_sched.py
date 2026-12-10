import unittest

from samanvay.extract import tcs_sched
from tests._schedfix import rows, run


class TcsSchedTest(unittest.TestCase):
    def test_rows_and_summary_v1(self):
        c, st, truth = run(tcs_sched, "05_tcs_schedule.pdf", "TCS_SCHEDULE")
        self.assertEqual(st["rows_parsed_pct"], 100.0)
        got = sorted((int(r["from_m"]), int(r["to_m"]), float(r["length_m"]), r["tcs_type"], r["_page"])
                     for r in rows(c, "tcs_row"))
        self.assertEqual(got, sorted((r["from_m"], r["to_m"], r["length_m"], r["tcs"], r["page"]) for r in truth["rows"]))
        # stated length and To - From are kept apart (D04: stated 590 vs computed 500)
        r = next(r for r in rows(c, "tcs_row") if int(r["from_m"]) == 18810)
        self.assertEqual((float(r["length_m"]), float(r["length_calc_m"])), (590.0, 500.0))
        stated = {r["_struct"]: float(r["total_length_m"]) for r in rows(c, "tcs_type") if "total_length_m" in r}
        self.assertEqual(stated, {k: float(v) for k, v in truth["summary"].items()})
        total = [float(r["total_length_m"]) for r in rows(c, "tcs_summary") if "total_length_m" in r]
        self.assertEqual(total, [truth["summary_total_m"]])
        self.assertEqual((st["summary_rows_stated"], st["summary_rows_derived"]), (4, 0))

    def test_tcs_id(self):
        self.assertEqual(tcs_sched.tcs_id("TCS 11b"), "TCS-11B")
        self.assertEqual(tcs_sched.tcs_id("Typical"), None)


if __name__ == "__main__":
    unittest.main()
