import json, unittest
from pathlib import Path

from samanvay import db
from samanvay.extract import pp
from samanvay.extract.drawing import Line

FIX = Path(__file__).resolve().parent / "fixtures"


def run(name):
    c = db.connect(":memory:")
    doc = c.execute("SELECT * FROM document WHERE id=?",
                    (db.insert_document(c, sha256="-", rel_path="pp.pdf", role="PLAN_PROFILE"),)).fetchone()
    st = pp.extract(c, doc, str(FIX / name / "07_plan_profile.pdf"))
    return st, c


def facts(c, entity, attribute):
    return [f for f in db.facts_for(c, entity=entity, attribute=attribute)]


class SyntheticPP(unittest.TestCase):
    def check(self, name):
        truth = json.loads((FIX / name / "truth.json").read_text())["docs"]["07_plan_profile.pdf"]
        st, c = run(name)
        self.assertEqual((st["sheets"], st["sheets_with_range"], st["sheets_range_agreed"], st["timeouts"]), (6, 6, 6, 0))
        got = {f["page"]: (int(f["value"]), f["agreement"]) for f in facts(c, "pp_sheet", "from_m")}
        to = {f["page"]: int(f["value"]) for f in facts(c, "pp_sheet", "to_m")}
        for s in truth["sheets"]:
            self.assertEqual((got[s["page"]], to[s["page"]]), ((s["from_m"], 1.0), s["to_m"]))
        # curve boxes: every value, radius verified by the strip label
        curves = {}
        for f in db.facts_for(c, entity="curve"):
            curves.setdefault(f["key_struct"], {})[f["attribute"]] = f
        self.assertEqual(len(curves), len(truth["curve_boxes"]))
        for t in truth["curve_boxes"]:
            cv = curves[f"HIP@{round(t['hip_m'])}"]
            with self.subTest(hip=t["hip_m"]):
                self.assertEqual(cv["hip_m"]["page"], t["page"])
                for a, k in (("radius_m", "radius_m"), ("lc_m", "length_m"), ("transition_m", "Ls_m"),
                             ("design_speed_kmph", "speed_kmph"), ("superelevation_pct", "e_pct")):
                    self.assertAlmostEqual(float(cv[a]["value"]), t[k])
                self.assertEqual(cv["radius_m"]["agreement"], 1.0)
        # structure callouts (type + chainage + span) and junctions
        st_ = {f["key_struct"]: f for f in facts(c, "structure", "type")}
        spans = {f["key_struct"]: f for f in facts(c, "structure", "span_m")}
        nsp = {f["key_struct"]: f for f in facts(c, "structure", "n_spans")}
        junc = {int(f["value"]) for f in facts(c, "junction", "chainage_m")}
        for t in truth["callouts"]:
            with self.subTest(callout=t):
                if t["type"] == "JUNCTION":
                    self.assertIn(t["chainage_m"], junc)
                    continue
                key = f"{t['type']}@{t['chainage_m']}"
                self.assertEqual(st_[key]["page"], t["page"])
                self.assertAlmostEqual(float(spans[key]["value"]), t["span_m"])
                self.assertEqual(int(nsp[key]["value"]), t["nspans"])
                # detail strip + 'TYPE:' callout -> type/chainage verified, span anchored to them
                self.assertEqual((st_[key]["agreement"], spans[key]["agreement"]), (1.0, 1.0))
        self.assertEqual(st["structure_callouts"] + st["junction_callouts"], len(truth["callouts"]))
        # grades: every label read; a grade bracketed by two PVIs on the sheet is verified against them
        g = facts(c, "grade", "grade_pct")
        self.assertEqual(sorted((f["page"], float(f["value"])) for f in g),
                         sorted((t["page"], t["grade_pct"]) for t in truth["grades"]))
        frm = {f["key_struct"]: int(f["value"]) for f in facts(c, "grade", "from_m")}
        for f in g:
            if f["agreement"] == 1.0:
                t = next(t for t in truth["grades"] if t["from_m"] == frm[f["key_struct"]])
                self.assertAlmostEqual(float(f["value"]), t["grade_pct"])
        self.assertGreaterEqual(st["grades_agreed"], 6)

    def test_synth_v1(self):
        self.check("synth_v1")

    def test_synth_clean(self):
        self.check("synth_clean")


def L(text, x0, y0, w=60):
    return Line(text, (x0, y0, x0 + w, y0 + 8), "text")


class Parsers(unittest.TestCase):
    def test_range_needs_two_tokens(self):
        ticks = [L(f"125+{m:03d}", 81, 100 + m) for m in range(0, 1000, 20)]
        plan = [L(f"{125 + m // 1000}+{m % 1000:03d}", 300 + m // 3, 400 + (m // 100) ** 2) for m in range(0, 1001, 100)]
        rng, _, ok, why = pp.sheet_range([L("125+000 to 126+000", 73, 1118)] + ticks + plan)
        self.assertEqual((rng, ok), ((125000, 126000), True))
        rng, _, ok, why = pp.sheet_range(ticks)   # service-road sheet: tick series only
        self.assertEqual((ok, why), (False, "no_title_range"))

    def test_callout_second_token(self):
        lines = [L("B.C", 536, 170, 9), L("125+270", 540, 180), L("1X6.0 M", 515, 190),
                 L("TYPE: BOX CULVERT", 900, 300), L("CHAINAGE:125+270", 900, 309), L("ROAD INTERSECTION", 50, 50),
                 L("170+000", 50, 60)]
        out = pp.callouts(lines, (125000, 126000))
        self.assertEqual([(o["type"], o["ch"], o["tokens"], o["ok"]) for o in out], [("BOX", 125270, 2, True)])
        self.assertEqual(out[0]["span"][0], (1, 6.0))
        self.assertTrue(out[0]["span_ok"])        # span printed once, anchored to a verified structure
        one = pp.callouts(lines[:3], (125000, 126000))   # single token: span not verified either
        self.assertEqual((one[0]["ok"], one[0]["span_ok"]), (False, False))
        two = pp.callouts(lines[:5] + [L("SPAN: 2X6m", 900, 318)], (125000, 126000))   # spans disagree
        self.assertEqual((two[0]["ok"], two[0]["span_ok"]), (True, False))


if __name__ == "__main__":
    unittest.main()
