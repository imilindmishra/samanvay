"""C08-EXIST: Schedule A existing lane configuration vs existing carriageway table (synthetic rows)."""
import unittest

from samanvay import db
from samanvay.rules.consistency import _cw_arrangement, _lane_arrangement
from tests._rulefix import Pkg, keys, run


def row(p, entity, frm, to, page, text=None, **attrs):
    """One Schedule A table row: one extract, one fact per attribute (as the extractor stores it)."""
    ex = db.insert_extract(p.c, doc_id=p.doc("SCHEDULE_A"), page=page, extractor="test", text=text)
    for a, v in {"from_m": frm, "to_m": to, "ch_system": "existing", **attrs}.items():
        db.insert_fact(p.c, extract_id=ex, entity=entity, attribute=a, value=str(v), source_role="SCHEDULE_A")


def stretch(p, frm, to, lanes):
    row(p, "existing_stretch", frm, to, 2, lanes=lanes)


def cw(p, frm, to, text, row_text=None, **attrs):
    row(p, "existing_carriageway", frm, to, 6, text=row_text, carriageway_text=text, **attrs)


class Readers(unittest.TestCase):
    def test_lane_text(self):
        for t, want in [("Two-Lane + PS", "single"), ("2-lane with paved shoulder", "single"),
                        ("Intermediate Lane", "single"), ("Single lane", "single"), ("4-Lane Divided", "dual"),
                        ("Six lane", "dual"), ("4 lane undivided", None), ("Dual carriageway", "dual"),
                        ("Three lane", None), ("2-lane / 4-lane", None), ("Built-up", None), ("", None),
                        ("Divided 2-lane", None), ("2 Lane with divided carriageway in built-up", None),
                        ("Divided carriageway", "dual"), ("2l+ps", "single"), ("4L", "dual"),
                        ("2-lane with paved shoulders", "single"), ("four lane (divided)", "dual"),
                        ("2 lanes each direction", None), ("Two lane each side", None), ("2-lane + 2-lane", None),
                        ("2 x 2-lane", None), ("2 lane each carriageway", None), ("2/4 lane", None),
                        ("2-4 lane", None), ("2 to 4 lane", None), ("Two/Four Lane", None), ("1.5 lane", None)]:
            self.assertEqual(_lane_arrangement(t), want, t)

    def test_carriageway_text(self):
        self.assertEqual(_cw_arrangement("7.0", 5.0)[0], "single")
        self.assertEqual(_cw_arrangement("7.5 + 7.5", 5.0)[0], "dual")
        self.assertEqual(_cw_arrangement("2 x 7.0", 5.0)[0], "dual")
        self.assertIsNone(_cw_arrangement("3.5 + 3.5", 5.0)[0])   # lane-by-lane widths
        self.assertIsNone(_cw_arrangement("-", 5.0)[0])
        self.assertEqual(_cw_arrangement("7.0 & 7.0", 5.0)[0], "dual")
        self.assertEqual(_cw_arrangement("7.0 m and 7.0 m", 5.0)[0], "dual")
        for t in ("5.5-7.0", "5.5 - 7.0", "7.0 to 7.5", "7.0/7.5", "6.0 to 7.0 (varies)", "Varies 7.0-10.0",
                  "5.5 – 7.0", "7.0 m each side", "7.5 (each)", "7.0 m (both side)", "7.0 either side",
                  "7.0 per side", "7.0 LHS", "3.75", "2 x 3.5", "5.5 & 7.0", "5.5 and 7.0", "7.0 and 7.5",
                  "2 lane divided"):
            self.assertIsNone(_cw_arrangement(t, 5.0)[0], t)


class Rule(unittest.TestCase):
    def test_planted_two_lane_over_dual(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Two-lane with paved shoulder")
        cw(p, 10000, 12000, "7.0 + 7.0")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), ["lanes:existing@10000"])
        f = out["FINDING"][0]
        self.assertEqual(f["severity"], "Minor")
        self.assertIn("7.0 + 7.0", f["observed_value"])
        self.assertTrue(f["action"])
        sides = {s for (s,) in p.c.execute("SELECT side FROM evidence WHERE finding_id=?", (f["id"],))}
        self.assertEqual(sides, {"A", "B"})

    def test_control_four_lane_divided_on_dual(self):
        p = Pkg()
        stretch(p, 10000, 12000, "4-Lane Divided")
        cw(p, 10000, 12000, "7.0 + 7.0")
        stretch(p, 12000, 15000, "Two-Lane + PS")
        cw(p, 12000, 15000, "7.0")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), [])
        self.assertEqual(keys(out, "PASS"), ["lanes:existing@10000", "lanes:existing@12000"])

    def test_unrecognised_text_abstains(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Earthen track")
        cw(p, 10000, 12000, "7.0 + 7.0")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), [])
        nv = out["NOT_VERIFIABLE"]
        self.assertEqual(len(nv), 1)
        self.assertIn("not recognised", nv[0]["reason"])

    def test_no_overlap_and_touching_rows_abstain(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Two-Lane")
        cw(p, 12000, 14000, "7.0 + 7.0")       # only touches the stretch end
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), [])
        self.assertIn("no carriageway row", out["NOT_VERIFIABLE"][0]["reason"])

    def test_partial_overlaps_reported_once(self):
        p = Pkg()
        stretch(p, 10000, 20000, "Two-Lane + PS")
        cw(p, 9000, 11000, "7.0 + 7.0")
        cw(p, 11000, 18000, "7.0")
        cw(p, 18000, 21000, "7.5 + 7.5")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), ["lanes:existing@10000"])
        f = out["FINDING"][0]
        n_b = p.c.execute("SELECT count(*) FROM evidence WHERE finding_id=? AND side='B'", (f["id"],)).fetchone()[0]
        self.assertEqual(n_b, 2)

    def test_wide_single_width_for_divided_abstains(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Four-Lane")
        cw(p, 10000, 12000, "14.0")             # may be the total of both carriageways
        stretch(p, 12000, 14000, "Four-Lane")
        cw(p, 12000, 14000, "7.0")              # may be the width of one carriageway of a divided road
        stretch(p, 14000, 16000, "Four-Lane Divided")
        cw(p, 14000, 16000, "Single")           # the word itself: a clear contradiction
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), ["lanes:existing@14000"])
        self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["lanes:existing@10000", "lanes:existing@12000"])

    def test_ranges_and_side_widths_abstain(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Two-Lane + PS")
        cw(p, 10000, 12000, "5.5 - 7.0")          # a range, not two carriageways
        stretch(p, 12000, 14000, "Four-Lane")
        cw(p, 12000, 14000, "7.0 m each side")    # one side of a dual road
        stretch(p, 14000, 16000, "Divided 2-lane")
        cw(p, 14000, 16000, "7.0 + 7.0")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), [])
        self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["lanes:existing@10000", "lanes:existing@12000",
                                                       "lanes:existing@14000"])

    def test_free_text_outside_whitelists_abstains(self):
        cases = [("2 lanes each direction", "7.0 + 7.0"), ("Two lane each side", "7.5 + 7.5"),
                 ("2-lane + 2-lane", "7.0 + 7.0"), ("2 x 2-lane", "2 x 7.0"), ("2 lane each carriageway", "7.0 + 7.0"),
                 ("2/4 lane", "7.0"), ("2-4 lane", "7.0"), ("2 to 4 lane", "7.0"), ("Two/Four Lane", "7.0"),
                 ("1.5 lane", "5.5"), ("Two-lane", "5.5 & 7.0"), ("Two-lane", "5.5 and 7.0"),
                 ("Two-lane", "7.0 and 7.5"), ("Two-lane", "2 lane divided"), ("Intermediate lane", "5.5 and 7.0")]
        for lt, ct in cases:
            p = Pkg()
            stretch(p, 10000, 12000, lt)
            cw(p, 10000, 12000, ct)
            out = run(p.c, p.run, "C08-EXIST")
            self.assertEqual(keys(out), [], (lt, ct))
            self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["lanes:existing@10000"], (lt, ct))

    def test_whitelisted_forms_still_flag(self):
        for lt, ct in [("2l+ps", "7.0 & 7.0"), ("Two-Lane + PS", "2 x 7.0"), ("4-lane divided", "single")]:
            p = Pkg()
            stretch(p, 10000, 12000, lt)
            cw(p, 10000, 12000, ct)
            self.assertEqual(keys(run(p.c, p.run, "C08-EXIST")), ["lanes:existing@10000"], (lt, ct))

    def test_side_named_header_abstains(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Four-Lane")
        cw(p, 10000, 12000, "7.0")
        d = p.doc("SCHEDULE_A")
        p.c.executemany("INSERT INTO table_cell (doc_id, tpage, tbl, row_no, col_no, page, header, text, num)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        [(d, 6, 0, 2, 3, 6, "Carriageway Width (m) LHS", "7.0", 7.0),
                         (d, 6, 0, 2, 4, 6, "Paved Shoulder (m)", "1.5", 1.5)])
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), [])
        self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["lanes:existing@10000"])

    def test_lone_width_over_dual_stretch_abstains(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Four-Lane")
        cw(p, 10000, 12000, "7.0", row_text="1 | 10+000 | 12+000 | 2000.00 | 7.0 | 7.0 | 1.5 + 1.5",
           paved_shoulder_text="1.5 + 1.5", length_m="2000.0")
        stretch(p, 12000, 14000, "Four-Lane")
        cw(p, 12000, 14000, "7.0", row_text="2 | 12+000 | 14+000 | 2000.00 | 7.0 | 1.5 + 1.5",
           paved_shoulder_text="1.5 + 1.5", length_m="2000.0")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertEqual(keys(out), [])      # a lone 7.0 may be one carriageway of a divided road
        self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["lanes:existing@10000", "lanes:existing@12000"])

    def test_missing_carriageway_table(self):
        p = Pkg()
        stretch(p, 10000, 12000, "Two-Lane")
        out = run(p.c, p.run, "C08-EXIST")
        self.assertIn("missing input", out["NOT_VERIFIABLE"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
