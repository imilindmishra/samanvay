"""Loop 2 (B1): vertically merged body cells filled down (table engine); C04 width differences keep the rule's
severity (an estimate number has no printed precision to grade by)."""
import tempfile, unittest
from pathlib import Path

import pymupdf

from samanvay import db, tables
from samanvay.extract import sch_b
from tests._rulefix import Pkg, run

X = [40, 80, 200, 280, 520]          # column edges: Sr | Chainage | Length | Remarks
Y0, H = 120, 20


def grid_pdf(path, title, nrows, cells):
    """One-page PDF with a ruled table: cells = [(row0, row1, col, text)] (a cell spans rows row0..row1); every
    other grid slot is an empty cell. Rules are drawn around each cell, so a spanning cell has no inner rule."""
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((40, 100), title, fontsize=10)
    y = [Y0 + i * H for i in range(nrows + 1)]
    taken = {(r, c) for r0, r1, c, _ in cells for r in range(r0, r1 + 1)}
    boxes = [(r0, r1, c, v) for r0, r1, c, v in cells] + [(r, r, c, "") for r in range(nrows)
                                                          for c in range(len(X) - 1) if (r, c) not in taken]
    sh = pg.new_shape()
    for r0, r1, c, v in boxes:
        sh.draw_rect(pymupdf.Rect(X[c], y[r0], X[c + 1], y[r1 + 1]))
    sh.finish(color=(0, 0, 0), width=0.6)
    sh.commit()
    for r0, r1, c, v in boxes:
        if v:
            pg.insert_text((X[c] + 2, (y[r0] + y[r1 + 1]) / 2 + 3), v, fontsize=7)
    doc.save(path)
    return path


def merged_pdf(path):
    """Schedule B style slip-road table: header + 4 rows. Rows 1-2 share one merged remark cell AND one merged
    length cell; row 3 has an ordinary empty remark cell. Returns path."""
    cells = [(0, 0, 0, "Sr. No."), (0, 0, 1, "Chainage"), (0, 0, 2, "Length (m)"), (0, 0, 3, "Remarks"),
             (1, 1, 0, "1"), (1, 1, 1, "10+100 to 10+400"), (1, 2, 2, "300"),
             (1, 2, 3, "Existing road to be used as Truck Lay Bye"),
             (2, 2, 0, "2"), (2, 2, 1, "12+700 to 13+100"),
             (3, 3, 0, "3"), (3, 3, 1, "20+000 to 20+500"), (3, 3, 2, "500"),
             (4, 4, 0, "4"), (4, 4, 1, "22+000 to 22+300"), (4, 4, 2, "300"), (4, 4, 3, "Plain remark")]
    return grid_pdf(path, "2.8.4 Slip Road", 5, cells)


def deep_header_pdf(path):
    """A 4-row header with header cells merged over several header rows; its second row holds only spanned slots
    and one empty cell, so the engine's header test stops after the first row. Then data rows, the first two
    sharing one merged remark. Returns path."""
    cells = [(0, 3, 0, "Sr. No."), (0, 1, 1, "Design Chainage"), (2, 3, 1, "(Km)"),
             (0, 2, 2, "Width"), (3, 3, 2, "(m)"), (0, 0, 3, "Remarks"), (1, 1, 3, ""),
             (2, 3, 3, "Location of facility"),
             (4, 4, 0, "1"), (4, 4, 1, "10+100"), (4, 4, 2, "12.5"),
             (4, 5, 3, "Existing road to be used as Truck Lay Bye"),
             (5, 5, 0, "2"), (5, 5, 1, "12+700"), (5, 5, 2, "10.0"),
             (6, 6, 0, "3"), (6, 6, 1, "14+000"), (6, 6, 2, "10.0"), (6, 6, 3, "Plain remark")]
    return grid_pdf(path, "2.8.4 Slip Road", 7, cells)


class MergedCellTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pdf = merged_pdf(str(Path(cls.tmp.name) / "sch_b.pdf"))
        tabs, _ = tables.extract_tables(cls.pdf, second_opinion=False)
        cls.t = max(tabs, key=lambda t: len(t.raw))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_merged_remark_reaches_both_rows(self):
        body = self.t.body
        self.assertEqual(len(body), 4, body)
        self.assertIn("Truck Lay Bye", body[0][3])
        self.assertEqual(body[1][3], body[0][3])          # planted: merged remark filled into the second row

    def test_plain_empty_cell_not_filled(self):
        self.assertEqual(self.t.body[2][3], "")            # control: an ordinary empty cell stays empty
        self.assertEqual(self.t.body[3][3], "Plain remark")

    def test_numeric_cell_not_duplicated(self):
        self.assertEqual(self.t.body[0][2], "300")
        self.assertEqual(self.t.body[1][2], "")             # control: a merged number is not copied down

    def test_sch_b_emits_facility_for_both_rows(self):
        res = sch_b.parse(self.pdf)
        facs = sorted(f["chainage_m"] for f in res["facilities"] if f["type"] == "truck_lay_bye")
        self.assertEqual(facs, [10100, 12700])

    def test_fill_needs_geometry(self):
        t = tables.Table(page=1, bbox=(0, 0, 1, 1), raw=[["h1", "h2"], ["1", "Remark"], ["2", None]],
                         row_bboxes=[], header_rows=1,
                         cells=[[(0, 0, 1, 10), (1, 0, 2, 10)], [(0, 10, 1, 20), (1, 10, 2, 20)], [(0, 20, 1, 30), None]])
        tables.fill_merged_down(t)                         # the cell above ends where the row starts: no span
        self.assertEqual((t.filled, t.body[1][1]), ({}, ""))

    def test_raw_cells_unchanged(self):
        # raw (table_cell, and Schedule A summary tables that take the last cell as value and the longest other cell
        # as label, cell by cell from raw) keeps the page as printed; only body rows see the filled text
        self.assertIsNone(self.t.raw[self.t.header_rows + 1][3])
        rows = [[v for v in r if v and v.strip()] for r in self.t.raw[self.t.header_rows:]]
        self.assertEqual(rows[1], ["2", "12+700 to 13+100"])


class DeepHeaderTest(unittest.TestCase):
    def test_header_cells_not_filled(self):
        with tempfile.TemporaryDirectory() as d:
            pdf = deep_header_pdf(str(Path(d) / "h.pdf"))
            labels = {}
            for fill in (True, False):
                orig = tables.fill_merged_down
                if not fill:
                    tables.fill_merged_down = lambda t: None
                try:
                    tabs, _ = tables.extract_tables(pdf, second_opinion=False, stitch=False)
                finally:
                    tables.fill_merged_down = orig
                t = max(tabs, key=lambda t: len(t.raw))
                labels[fill] = sch_b.labels_of(t)
                if fill:
                    first = next(i for i, r in enumerate(t.raw) if any(c and any(ch.isdigit() for ch in c) for c in r))
                    self.assertEqual((t.header_rows, first), (1, 4), t.raw)   # engine header shorter than printed
                    self.assertEqual(list(t.filled), [(5, 3)])                 # no header cell filled
                    body = t.body[first - t.header_rows:]
                    self.assertEqual([r[3] for r in body[:2]], ["Existing road to be used as Truck Lay Bye"] * 2)
                    self.assertEqual(body[1][2], "10.0")
            self.assertEqual(labels[True], labels[False])                            # labels unchanged


def struct(p, role, typ, ch, **attrs):
    ex = db.insert_extract(p.c, doc_id=p.doc(role), page=1)
    for a, v in {"type": typ, "type_family": "bridge" if typ in ("MNB", "MJB") else "culvert", "chainage_m": ch,
                 **attrs}.items():
        db.insert_fact(p.c, extract_id=ex, entity="structure", key_chainage_m=ch, key_struct=f"{typ}@{ch}",
                       attribute=a, value=str(v), source_role=role)


class WidthTest(unittest.TestCase):
    def test_width_difference_keeps_rule_severity(self):
        p = Pkg()
        for ch, b, e in ((1000, "22.2", "22"), (2000, "22.0", "22.02")):
            struct(p, "SCHEDULE_B", "MNB", ch, width_m=b)
            struct(p, "COST_ESTIMATE", "MNB", ch, width_m=e)
        f = {r["fingerprint"].split("|")[1]: r for r in run(p.c, p.run, "C04").get("FINDING", [])}
        self.assertEqual(f["structure_width:MNB@1000"]["severity"], "Major")      # planted: a whole-number estimate
        self.assertNotIn("structure_width:MNB@2000", f)                           # control: within width_tol_m


if __name__ == "__main__":
    unittest.main()
