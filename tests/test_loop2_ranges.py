"""Loop 2: Schedule B range tables read generically (merged two-row headers, continued tables, sub/grand totals) and
their checks: row To - From and LHS + RHS (C42), totals vs their own column (C42 / C05), overlapping same-side rows
(C24-RANGE), rows out of chainage order (C23). Each check: a planted case that must be caught and a control."""
import tempfile, unittest
from pathlib import Path

import pymupdf

from samanvay.extract import sch_b
from tests._rulefix import Pkg, keys, run

TMP = tempfile.TemporaryDirectory()
MERGED = [["Sr. No.", "Design Chainage (km)", None, "Length (m)", None, "Total Length (m)"],
          ["^", "From", "To", "LHS", "RHS", "^"]]
MERGED_W = [40, 80, 80, 60, 60, 80]
WALL = [["Sr. No.", "Chainage From", "Chainage To", "Length (m)", "Side", "Height (m)", "Type"]]
WALL_W = [40, 70, 70, 60, 45, 55, 90]


def ch(m):
    return f"{m // 1000}+{m % 1000:03d}"


def draw(page, y, grid, widths, rowh=16):
    """Ruled table; None = merged with the cell on the left, '^' = merged with the cell above."""
    xs = [40]
    for w in widths:
        xs.append(xs[-1] + w)
    for r, row in enumerate(grid):
        for c, v in enumerate(row):
            if v is None or v == "^":
                continue
            c2, r2 = c + 1, r + 1
            while c2 < len(row) and row[c2] is None:
                c2 += 1
            while r2 < len(grid) and grid[r2][c] == "^":
                r2 += 1
            rect = pymupdf.Rect(xs[c], y + r * rowh, xs[c2], y + r2 * rowh)
            page.draw_rect(rect, color=(0, 0, 0), width=0.6)
            page.insert_text((rect.x0 + 2, rect.y0 + 11), str(v), fontsize=8)
    return y + len(grid) * rowh + 20


def build(name, parts):
    """parts: ('h', text) heading | ('t', header, rows, widths) table | ('page',) new page. Returns parse() result."""
    doc = pymupdf.open()
    page, y = doc.new_page(), 50
    for p in parts:
        if p[0] == "page":
            page, y = doc.new_page(), 50
        elif p[0] == "h":
            page.insert_text((40, y), p[1], fontsize=10); y += 20
        else:
            y = draw(page, y, p[1] + p[2], p[3])
    path = Path(TMP.name) / f"{name}.pdf"
    doc.save(path); doc.close()
    return sch_b.parse(path)


def stored(res):
    p = Pkg()
    d = p.doc("SCHEDULE_B")
    sch_b.store(p.c, p.c.execute("SELECT * FROM document WHERE id=?", (d,)).fetchone(), res)
    return p


def barrier(rows, sub=("2000", "2000"), grand="4000", split=3):
    """Crash-barrier table, merged two-row header, continued on a second page with the header repeated."""
    body = [[str(i + 1), ch(a), ch(b), str(l), str(r), str(t)] for i, (a, b, l, r, t) in enumerate(rows)]
    tail = [["Sub Total on each side", None, None, sub[0], sub[1], ""], ["Total Length (m)", None, None, grand, None, None]]
    return [("h", "2.12 Crash Barrier"), ("t", MERGED, body[:split], MERGED_W), ("page",),
            ("t", MERGED, body[split:] + tail, MERGED_W)]


GOOD = [(10000, 10400, 400, 400, 800), (11000, 11300, 300, 300, 600), (12000, 12500, 500, 500, 1000),
        (13000, 13200, 200, 200, 400), (14000, 14600, 600, 600, 1200)]


def wall(rows, heading="2.14 Retaining Wall", unit_hdr=None, total=None):
    hdr = [list(WALL[0])]
    if unit_hdr:
        hdr[0][3] = unit_hdr
    body = [[str(i + 1), ch(a), ch(b), str(l), s, "1.5", typ] for i, (a, b, l, s, typ) in enumerate(rows)]
    if total is not None:
        body.append(["Total", None, None, total, "", "", ""])
    return [("h", heading), ("t", hdr, body, WALL_W)]


def fkeys(out, prefix):
    return [k for k in keys(out) if k.startswith(prefix)]


class MergedHeaderContinuedTable(unittest.TestCase):
    def test_rows_sides_totals_and_one_table_id(self):
        res = build("merged", barrier(GOOD))
        rr = [r for r in res["ranges"] if r["kind"] == "range_row"]
        self.assertEqual([(r["from_m"], r["to_m"], r["length_lhs_m"], r["length_rhs_m"], r["length_m"]) for r in rr],
                         [(a, b, float(l), float(r), float(t)) for a, b, l, r, t in GOOD])
        self.assertEqual({r["table_id"] for r in rr}, {"T1.1"})                # continued table = one table
        self.assertEqual({r["table"].page for r in rr}, {1, 2})
        tots = [(t["level"], {k: v for k, (v, _) in t["values"].items()}) for t in res["totals"]]
        self.assertEqual(tots, [("sub", {"lhs": 2000.0, "rhs": 2000.0}), ("grand", {"length": 4000.0})])

    def test_correct_table_passes(self):
        p = stored(build("good", barrier(GOOD)))
        out = run(p.c, p.run, "C42", "C24-RANGE")
        self.assertEqual(keys(out), [])
        self.assertTrue(any(k.startswith("schedule_total:SCHEDULE_B.T1.1#") for k in keys(out, "PASS")))

    def test_planted_row_and_total_errors_caught(self):
        rows = list(GOOD)
        rows[1] = (11000, 11500, 300, 300, 600)                      # To - From 500, sides 300
        rows[3] = (13000, 13200, 200, 200, 500)                      # LHS + RHS 400, row total 500
        p = stored(build("bad", barrier(rows)))                       # grand 4000 = sub-totals, row totals 4100
        out = run(p.c, p.run, "C42")
        self.assertEqual(fkeys(out, "schedule_total"), sorted([
            "schedule_total:SCHEDULE_B.T1.1@11000", "schedule_total:SCHEDULE_B.T1.1@13000.sides",
            "schedule_total:SCHEDULE_B.T1.1#2"]))
        msgs = " | ".join(f["message"] for f in out["FINDING"])
        self.assertIn("stated Total 4000 m, the rows add up to 4100 m", msgs)
        sev = {f["fingerprint"].split("|")[1]: f["severity"] for f in out["FINDING"]}
        self.assertEqual(sev["schedule_total:SCHEDULE_B.T1.1#2"], "Minor")      # 100 m: beyond any rounding

    def test_partial_side_is_not_a_mismatch(self):
        rows = list(GOOD)
        rows[2] = (12000, 12500, 500, 90, 590)                       # RHS covers 90 m of the stretch only
        p = stored(build("partial", barrier(rows, sub=("2000", "1590"), grand="3590")))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])


class TotalsOwnColumn(unittest.TestCase):
    def test_wrong_side_subtotal_caught(self):
        p = stored(build("sub", barrier(GOOD, sub=("2000", "2100"))))
        self.assertEqual(fkeys(run(p.c, p.run, "C42"), "schedule_total"), ["schedule_total:SCHEDULE_B.T1.1#1.rhs"])

    def test_flat_tolerance_for_integer_rows(self):
        rows = [(10000 + 1000 * i, 10100 + 1000 * i, 100, "LHS", "RCC") for i in range(12)]
        p = stored(build("flat_bad", wall(rows, total="1203")))      # n x 1 m would let 1203 pass
        out = run(p.c, p.run, "C42")
        self.assertEqual(fkeys(out, "schedule_total"), ["schedule_total:SCHEDULE_B.T1.1#1"])
        self.assertEqual({f["severity"] for f in out["FINDING"]}, {"Advisory"})   # within a metre per row
        p = stored(build("flat_ok", wall(rows, total="1,200")))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])

    def test_total_in_km_and_km_rows(self):
        rows = [(10000, 10450, 450, "LHS", "RCC"), (11000, 11900, 900, "LHS", "RCC")]
        p = stored(build("km_ok", wall(rows, total="1.35 km")))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])
        p = stored(build("km_bad", wall(rows, total="1.25 km")))
        self.assertEqual(fkeys(run(p.c, p.run, "C42"), "schedule_total"), ["schedule_total:SCHEDULE_B.T1.1#1"])
        km = [(10000, 10450, "0.45", "LHS", "RCC"), (11000, 11900, "0.90", "LHS", "RCC")]
        p = stored(build("km_rows", wall(km, unit_hdr="Length (km)", total="1.35")))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])                  # rows and total in km: rounded, agree

    def test_service_road_total_is_its_own_column(self):
        """C05: a Total equal to LHS + RHS sums but not to the row totals (one row total wrong) is reported."""
        hdr = [["Sr. No.", "From", "To", "Length (m) LHS", "Length (m) RHS", "Total (m)"]]
        def table(t2, tot):
            body = [["1", "10+000", "10+500", "500", "500", "1000"], ["2", "12+000", "12+300", "300", "300", t2],
                    ["Total", "", "", "", "", tot]]
            return [("h", "2.8 Service Roads"), ("t", hdr, body, MERGED_W)]
        p = stored(build("sr_bad", table("650", "1600")))
        self.assertEqual(fkeys(run(p.c, p.run, "C05"), "schedule_total"), ["schedule_total:SCHEDULE_B.service_road#1"])
        p = stored(build("sr_ok", table("600", "1600")))
        self.assertEqual(keys(run(p.c, p.run, "C05")), [])

    def test_count_column_total(self):
        hdr = [["Sr. No.", "From", "To", "Length (m)", "Nos"]]
        def table(tot):
            body = [["1", "10+000", "10+500", "500", "17"], ["2", "12+000", "12+300", "300", "10"],
                    ["Total", "", "", "800", tot]]
            return [("h", "Street Lighting with barrier"), ("t", hdr, body, [40, 80, 80, 70, 60])]
        p = stored(build("cnt_bad", table("29")))
        self.assertEqual(fkeys(run(p.c, p.run, "C42"), "schedule_total"), ["schedule_total:SCHEDULE_B.T1.1#1.count"])
        p = stored(build("cnt_ok", table("27")))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])


class RowExemptions(unittest.TestCase):
    def test_slip_road_own_length_but_sides_add_up(self):
        hdr = [["Sr. No.", "From", "To", "Length (m) LHS", "Length (m) RHS", "Total (m)"]]
        def table(t1):
            body = [["1", "10+000", "10+400", "450", "450", t1], ["Total", "", "", "", "", t1]]
            return [("h", "2.9 Slip Roads"), ("t", hdr, body, MERGED_W)]
        p = stored(build("slip_ok", table("900")))                  # 450 != To - From 400: own length, not flagged
        self.assertEqual(keys(run(p.c, p.run, "C42", "C05")), [])
        p = stored(build("slip_bad", table("950")))
        self.assertIn("schedule_total:SCHEDULE_B.slip_road@10000.sides", keys(run(p.c, p.run, "C42")))

    def test_junction_and_both_sides_rows(self):
        rows = [(10000, 10200, 260, "LHS", "Near Junction"), (11000, 11300, 600, "BHS", "RCC")]
        p = stored(build("exempt", wall(rows, total="860")))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])


class Overlaps(unittest.TestCase):
    def test_same_side_overlap_caught_adjacent_and_other_side_not(self):
        rows = [(10000, 10300, 300, "LHS", "RCC"), (10250, 10400, 150, "LHS", "RCC"),   # 50 m overlap
                (10400, 10500, 100, "LHS", "RCC"),                                       # adjacent
                (10000, 10300, 300, "RHS", "RCC"), (10305, 10500, 195, "RHS", "RCC")]    # other side / 5 m gap
        p = stored(build("ovl", wall(rows)))
        self.assertEqual(fkeys(run(p.c, p.run, "C24-RANGE"), "duplicate"), ["duplicate:SCHEDULE_B.T1.1@10000-10250"])

    def test_contained_and_both_sides_rows(self):
        rows = [(10000, 10500, 500, "LHS", "RCC"), (10100, 10200, 100, "LHS", "RCC"), (12000, 12400, 800, "BHS", "RCC"),
                (12100, 12200, 100, "RHS", "RCC")]
        out = fkeys(run(*(lambda p: (p.c, p.run))(stored(build("cont", wall(rows)))), "C24-RANGE"), "duplicate")
        self.assertEqual(out, ["duplicate:SCHEDULE_B.T1.1@10000-10100", "duplicate:SCHEDULE_B.T1.1@12000-12100"])

    def test_small_joint_overlap_and_other_kind_not_flagged(self):
        rows = [(10000, 10300, 300, "LHS", "RCC"), (10295, 10400, 105, "LHS", "RCC"),   # 5 m joint
                (10100, 10200, 100, "LHS", "Gabion")]                                  # another kind of wall
        p = stored(build("joint", wall(rows)))
        self.assertEqual(keys(run(p.c, p.run, "C24-RANGE")), [])


class RowOrder(unittest.TestCase):
    def seq(self, starts, side="LHS"):
        return [(a, a + 100, 100, s, "RCC") for a, s in zip(starts, side if isinstance(side, list) else [side] * 99)]

    def test_appended_rows_of_one_side_caught(self):
        starts = [10000 + 1000 * i for i in range(18)] + [12500, 13500]        # 2 of 20 rows: 10 %
        p = stored(build("ord_app", wall(self.seq(starts, ["BHS"] * 18 + ["LHS", "RHS"]))))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"),
                         ["chainage_format:SCHEDULE_B.T1.1.order.RCC@12500", "chainage_format:SCHEDULE_B.T1.1.order.RCC@13500"])

    def test_out_of_order_row_caught(self):
        p = stored(build("ord_bad", wall(self.seq([10000, 11000, 12000, 13000, 14000, 15000, 9000]))))
        out = run(p.c, p.run, "C23")
        self.assertEqual(fkeys(out, "chainage_format:SCHEDULE_B.T1.1.order"),
                         ["chainage_format:SCHEDULE_B.T1.1.order.RCC@9000"])
        self.assertEqual({f["severity"] for f in out["FINDING"] if ".order" in f["fingerprint"]}, {"Advisory"})

    def test_sorted_and_side_by_side_tables_pass(self):
        p = stored(build("ord_ok", wall(self.seq([10000, 11000, 12000, 13000, 14000, 15000]))))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"), [])
        starts = [10000, 11000, 12000, 13000, 14000, 10000, 11000, 12000, 13000, 14000]   # LHS list, then RHS list
        p = stored(build("ord_sides", wall(self.seq(starts, ["LHS"] * 5 + ["RHS"] * 5))))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"), [])


class RangeRowWidths(unittest.TestCase):
    def pkg(self, w1, w2):
        tcs = [["Sr. No.", "From", "To", "Length (m)", "TCS No.", "Description"]]
        trows = [["1", "10+000", "12+000", "2000", "TCS-1", "Four lane divided carriageway"],
                 ["2", "12+000", "14+000", "2000", "TCS-2", "Four lane with 7.0 m service road on both sides"]]
        sr = [["Sr. No.", "From", "To", "Length (m)", "Width (m)", "TCS"]]
        srows = [["1", "12+000", "12+800", "800", w1, "TCS-2"], ["2", "13+000", "13+600", "600", w2, "TCS-2"]]
        return stored(build(f"w{w1}{w2}", [("h", "2.10 Typical Cross Section"), ("t", tcs, trows, [40, 60, 60, 60, 50, 220]),
                                           ("h", "2.8 Service Roads"), ("t", sr, srows, [40, 70, 70, 60, 60, 60])]))

    def test_length_in_width_cell_and_tcs_mismatch_caught(self):
        p = self.pkg("285", "5.5")
        self.assertEqual(keys(run(p.c, p.run, "C15-RANGE")), ["cross_section_width:SCHEDULE_B.service_road@12000",
                                                               "cross_section_width:SCHEDULE_B.service_road@13000"])

    def test_plausible_width_equal_to_tcs_passes(self):
        p = self.pkg("7.00", "7.0")
        out = run(p.c, p.run, "C15-RANGE")
        self.assertEqual(keys(out), [])
        self.assertEqual(len(keys(out, "PASS")), 2)



class Loop2Fixes(unittest.TestCase):
    """Adjudication / verification fixes: item-type runs for row order, existing + design pairs, linear Advisory band,
    count columns named 'Total Nos', ROW widths."""
    def order(self, out):
        return fkeys(out, "chainage_format:SCHEDULE_B.T1.1.order")

    def test_separate_item_appended_after_another_type_is_not_out_of_order(self):
        rows = [(10000 + 1000 * i, 10100 + 1000 * i, 100, "LHS", "RCC") for i in range(18)]
        ctl = rows + [(12500, 12600, 100, "LHS", "Lay Bye"), (13500, 13600, 100, "LHS", "")]
        p = stored(build("type_ctl", wall(ctl)))
        self.assertEqual(self.order(run(p.c, p.run, "C23")), [])
        bad = rows + [(12500, 12600, 100, "LHS", "RCC"), (13500, 13600, 100, "LHS", "RCC")]
        p = stored(build("type_bad", wall(bad)))
        self.assertEqual(self.order(run(p.c, p.run, "C23")), ["chainage_format:SCHEDULE_B.T1.1.order.RCC@12500",
                                                              "chainage_format:SCHEDULE_B.T1.1.order.RCC@13500"])

    def grouped(self, widening):
        """Work-zone list grouped by type of work, continued over a page: the first group's last location (type cell
        left blank on the new page) is followed by the next group's rows."""
        hdr = [["Sr. No.", "Chainage From", "Chainage To", "Length (m)", "Construction Activity"]]
        w = [40, 80, 80, 70, 120]
        g1 = [[str(i + 1), ch(20000 + 1000 * i), ch(20500 + 1000 * i), "500", "Flyover"] for i in range(5)]
        g2 = [["6", ch(26000), ch(26500), "500", ""]] + \
             [[str(7 + i), ch(a), ch(a + 500), "500", "Widening"] for i, a in enumerate(widening)]
        return [("h", "Work Zone Traffic Management"), ("t", hdr, g1, w), ("page",), ("t", hdr, g2, w)]

    def test_group_continued_from_previous_page_then_new_group(self):
        p = stored(build("grp_ctl", self.grouped([10000, 11000, 12000, 13000, 14000, 15000])))
        out = run(p.c, p.run, "C23")
        self.assertEqual(self.order(out), [])
        p = stored(build("grp_bad", self.grouped([10000, 11000, 12000, 13000, 14000, 15000, 16000, 17000, 9000])))
        self.assertEqual(self.order(run(p.c, p.run, "C23")), ["chainage_format:SCHEDULE_B.T1.1.order.Widening@9000"])

    def bypass(self, length):
        hdr = [["Sr. No.", "Existing Chainage From", "Existing Chainage To", "Design Chainage From",
                "Design Chainage To", "Length (km)"]]
        body = [["1", "10+000", "11+400", "10+050", "11+650", length]]
        return stored(build(f"byp{length}", [("h", "2.4 Bypass"), ("t", hdr, body, [40, 80, 80, 80, 80, 70])]))

    def test_bypass_length_follows_either_chainage_pair(self):
        p = self.bypass("1.60")                                         # design pair: 1600 m
        self.assertEqual(sorted(float(f["value"]) for f in p.c.execute(
            "SELECT value FROM fact WHERE entity='bypass' AND attribute IN ('from_m', 'to_m')")), [10050, 11650])
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])
        p = self.bypass("1.40")                                         # existing pair: 1400 m
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])
        p = self.bypass("2.00")
        self.assertEqual(keys(run(p.c, p.run, "C42")), ["schedule_total:SCHEDULE_B.bypass@10050"])

    def test_advisory_band_is_linear(self):
        km = [(10000 + 1000 * i, 10450 + 1000 * i, "0.45", "LHS", "RCC") for i in range(10)]
        p = stored(build("band", wall(km, unit_hdr="Length (km)", total="4.10")))   # 4.50 less a 400 m row
        out = run(p.c, p.run, "C42")
        self.assertEqual(fkeys(out, "schedule_total"), ["schedule_total:SCHEDULE_B.T1.1#1"])
        self.assertEqual({f["severity"] for f in out["FINDING"]}, {"Minor"})

    def test_total_nos_is_a_count_column(self):
        for lab in ("Total Nos", "Total No. of poles", "Nos", "Number of lights"):
            self.assertEqual(sch_b.len_role(lab), "count", lab)
        for lab, want in (("Sr. No.", None), ("Total Length (m)", "length"), ("Diversion (Yes/No)", None)):
            self.assertEqual(sch_b.len_role(lab), want, lab)
        hdr = [["Sr. No.", "From", "To", "Length (m)", "Total Nos"]]
        body = [["1", "10+000", "10+500", "500", "17"], ["2", "12+000", "12+300", "300", "10"], ["Total", "", "", "800", "27"]]
        p = stored(build("totnos", [("h", "Street Lighting with barrier"), ("t", hdr, body, [40, 80, 80, 70, 60])]))
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])
        self.assertEqual([f["value"] for f in p.c.execute("SELECT value FROM fact WHERE attribute='stated_total_count'")],
                         ["27.0"])

    def test_row_and_land_widths_are_not_banded(self):
        sr = [["Sr. No.", "From", "To", "Length (m)", "ROW Width (m)"]]
        body = [["1", "12+000", "12+800", "800", "60"], ["2", "13+000", "13+600", "600", "45"]]
        p = stored(build("rowsr", [("h", "2.8 Service Roads"), ("t", sr, body, [40, 70, 70, 60, 70])]))
        self.assertEqual(keys(run(p.c, p.run, "C15-RANGE")), [])
        land = [["Sr. No.", "From", "To", "Length (m)", "Width (m)"]]
        p = stored(build("land", [("h", "Land for wayside amenities"), ("t", land, body, [40, 70, 70, 60, 70])]))
        self.assertEqual(keys(run(p.c, p.run, "C15-RANGE")), [])


class Loop2FollowUps(unittest.TestCase):
    def test_alternating_types_judged_as_one_table(self):
        starts = [10000 + 1000 * i for i in range(12)]
        starts[6] = 2000
        rows = [(a, a + 100, 100, "LHS", "RCC" if i % 2 else "Gabion") for i, a in enumerate(starts)]
        p = stored(build("alt", wall(rows)))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"),
                         ["chainage_format:SCHEDULE_B.T1.1.order@2000"])
        rows = [(10000 + 1000 * i, 10100 + 1000 * i, 100, "LHS", "RCC" if i % 2 else "Gabion") for i in range(12)]
        p = stored(build("alt_ok", wall(rows)))                     # control: alternating types, sorted
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"), [])

    def test_type_unique_per_row_does_not_hide_an_overlap(self):
        names = ["Amtown", "Betpur", "Cidgaon", "Dorvad", "Elnagar", "Fatehpura"]
        spans = [(10000, 10300), (10250, 10400), (11000, 11200), (12000, 12200), (13000, 13200), (14000, 14200)]
        rows = [(a, b, b - a, "LHS", nm) for (a, b), nm in zip(spans, names)]
        p = stored(build("place", wall(rows)))
        self.assertEqual(fkeys(run(p.c, p.run, "C24-RANGE"), "duplicate"), ["duplicate:SCHEDULE_B.T1.1@10000-10250"])
        rows[1] = (10300, 10400, 100, "LHS", names[1])                # control: adjacent, no overlap
        p = stored(build("place_ok", wall(rows)))
        self.assertEqual(keys(run(p.c, p.run, "C24-RANGE")), [])

    def test_merged_existing_design_headers_name_the_pairs(self):
        hdr = [["Sr. No.", "Existing Chainage (km)", None, "Design Chainage (km)", None, "Length (km)"],
               ["^", "From", "To", "From", "To", "^"]]
        body = [["1", "10+000", "11+400", "20+050", "21+650", "1.60"]]
        p = stored(build("mbyp", [("h", "2.4 Bypass"), ("t", hdr, body, [40, 70, 70, 70, 70, 60])]))
        self.assertEqual(sorted(float(f["value"]) for f in p.c.execute(
            "SELECT value FROM fact WHERE entity='bypass' AND attribute IN ('from_m', 'to_m')")), [20050, 21650])
        self.assertEqual(keys(run(p.c, p.run, "C42")), [])

    def test_remarks_chainages_are_not_a_second_pair(self):
        hdr = [["Sr. No.", "From", "To", "Length (m)", "Remarks"]]
        body = [["1", "10+000", "10+500", "200", "diversion 10+100 to 10+300"]]
        p = stored(build("rem", [("h", "2.8 Service Roads"), ("t", hdr, body, [40, 70, 70, 60, 160])]))
        self.assertEqual(p.c.execute("SELECT count(*) FROM fact WHERE attribute LIKE 'alt_%'").fetchone()[0], 0)
        self.assertEqual(keys(run(p.c, p.run, "C42")), ["schedule_total:SCHEDULE_B.service_road@10000"])



class SideColumnNamedBySides(unittest.TestCase):
    """Loop 2 round 3: a side column headed 'LHS/RHS/Both' (no word 'side'), as in public schedules."""
    HDR = [["Sr. No.", "Chainage From", "Chainage To", "Width (m)", "LHS/RHS/Both", "Length (m)"]]
    W = [40, 70, 70, 50, 70, 60]

    def tab(self, rows):
        body = [[str(i + 1), ch(a), ch(b), "7.5", s, str(b - a)] for i, (a, b, s) in enumerate(rows)]
        return [("h", "2.13 Service roads"), ("t", self.HDR, body, self.W)]

    def test_other_side_rows_do_not_overlap_same_side_does(self):
        rows = [(10000, 10800, "LHS"), (10000, 10300, "RHS"), (10500, 10800, "RHS"), (12000, 12500, "Both")]
        p = stored(build("sidecol_ok", self.tab(rows)))
        self.assertEqual(fkeys(run(p.c, p.run, "C24-RANGE"), "duplicate"), [])
        rows = [(10000, 10800, "LHS"), (10500, 10900, "LHS"), (10000, 10300, "RHS")]
        p = stored(build("sidecol_bad", self.tab(rows)))
        self.assertEqual(fkeys(run(p.c, p.run, "C24-RANGE"), "duplicate"), ["duplicate:SCHEDULE_B.T1.1@10000-10500"])

    def test_list_grouped_by_side_is_in_order_but_a_disorder_within_a_side_is_not(self):
        lhs = [(10000 + 500 * i, 10100 + 500 * i, "LHS") for i in range(6)]
        rhs = [(10000 + 500 * i, 10100 + 500 * i, "RHS") for i in range(12)]
        p = stored(build("sidecol_ord", self.tab(lhs + rhs)))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"), [])
        rhs[8] = (9000, 9100, "RHS")
        p = stored(build("sidecol_ord_bad", self.tab(lhs + rhs)))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"),
                         ["chainage_format:SCHEDULE_B.T1.1.order.RHS@9000"])

    def test_short_left_list_then_long_right_list_is_in_order(self):
        """As printed, only the first right-side row breaks the ascent (1 of 45 rows, under the 10 % cut), so a
        table judged as one sequence would flag it; judged per side, both lists ascend."""
        lhs = [(10000 + 100 * i, 10050 + 100 * i, "LHS") for i in range(5)]
        rhs = [(10050, 10100, "RHS")] + [(10500 + 100 * i, 10550 + 100 * i, "RHS") for i in range(39)]
        p = stored(build("sidecol_short_lhs", self.tab(lhs + rhs)))
        self.assertEqual(fkeys(run(p.c, p.run, "C23"), "chainage_format:SCHEDULE_B.T1.1.order"), [])

if __name__ == "__main__":
    unittest.main()
