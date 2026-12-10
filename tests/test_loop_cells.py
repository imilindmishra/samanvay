"""table_cell: every cell of every schedule table is stored (not only cells named in facts); cells_captured score."""
import sys, tempfile, unittest
from pathlib import Path

from samanvay import db, jobs, tables as T
from samanvay.extract import sch_cd, schedtab as S, tcs_sched
from samanvay.web import auth
from tests._schedfix import run
from tests.test_tables import HEAD, draw_table, make_pdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eval"))
import score  # noqa: E402

PAGE1, PAGE2 = range(1, 40), range(40, 52)   # data rows make_pdf draws on page 1 / page 2


def expected(i):
    return [str(i), f"{10 + i}+{i * 37 % 1000:03d}", "Box culvert" if i < 40 else "Minor bridge", f"{i}x3" if i < 40 else "2x12"]


def new_doc(c, role="SCHEDULE_B", run_id=None):
    d = db.insert_document(c, run_id=run_id, sha256="-", rel_path="t.pdf", role=role)
    return c.execute("SELECT * FROM document WHERE id=?", (d,)).fetchone()


class CellStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pdf = str(Path(cls.tmp.name, "t.pdf"))
        make_pdf(cls.pdf)   # one table stitched over two pages, header repeated on page 2

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cells(self, c, doc_id):
        return {(r["row_no"], r["col_no"]): r for r in c.execute("SELECT * FROM table_cell WHERE doc_id=?", (doc_id,))}

    def test_every_cell_with_row_col_page(self):
        tabs, _ = T.extract_tables(self.pdf)
        c = db.connect(":memory:")
        doc = new_doc(c)
        n = T.store_cells(c, doc["id"], tabs)
        got = self.cells(c, doc["id"])
        self.assertEqual(n, len(got))
        self.assertEqual(len(got), 4 * (1 + len(PAGE1) + len(PAGE2)))
        for j, h in enumerate(HEAD):
            self.assertEqual((got[(0, j)]["text"], got[(0, j)]["page"]), (h, 1))
        for i in list(PAGE1) + list(PAGE2):
            for j, v in enumerate(expected(i)):
                r = got[(i, j)]
                self.assertEqual((r["text"], r["page"], r["header"], r["tpage"], r["tbl"]),
                                 (v, 1 if i < 40 else 2, HEAD[j], 1, 0), (i, j))
        self.assertEqual(got[(7, 0)]["num"], 7.0)
        self.assertIsNone(got[(7, 1)]["num"])            # chainage text kept as text, not a number
        self.assertEqual(T.store_cells(c, doc["id"], tabs), 0)   # a stored table is not stored twice

    def test_empty_cells_not_stored(self):   # control: blank cells add no rows
        import pymupdf
        pdf = str(Path(self.tmp.name, "blank.pdf"))
        d = pymupdf.open(); p = d.new_page(width=595, height=842)
        draw_table(p, 40, 60, [HEAD] + [[str(i), f"{i}+000", "", ""] for i in range(1, 6)])
        d.save(pdf)
        tabs, _ = T.extract_tables(pdf)
        c = db.connect(":memory:")
        doc = new_doc(c)
        T.store_cells(c, doc["id"], tabs)
        got = self.cells(c, doc["id"])
        self.assertEqual(len(got), 4 + 2 * 5)
        self.assertFalse(any(r["text"] == "" for r in got.values()))

    def test_first_row_stored_stores_whole_parse(self):
        """Extractors that only name some rows (S.emit -> tables.store_row) still fill every cell of the parse."""
        tabs, _ = S.load(self.pdf)
        c = db.connect(":memory:")
        doc = new_doc(c, "SCHEDULE_C")
        S.emit(c, doc, tabs[-1], 3, "facility", {"type": "x"}, extractor="t")
        S.emit(c, doc, tabs[-1], 4, "facility", {"type": "y"}, extractor="t")
        self.assertEqual(len(self.cells(c, doc["id"])), 4 * (1 + len(PAGE1) + len(PAGE2)))

    def test_schedule_extractors_fill_table_cell(self):
        for mod, name, role in ((sch_cd, "03_schedule_C.pdf", "SCHEDULE_C"), (sch_cd, "04_schedule_D.pdf", "SCHEDULE_D"),
                                (tcs_sched, "05_tcs_schedule.pdf", "TCS_SCHEDULE")):
            c, st, _ = run(mod, name, role)
            stored = c.execute("SELECT COUNT(*) FROM table_cell").fetchone()[0]
            tabs, _ = S.load(str(Path(__file__).parent / "fixtures" / "synth_v1" / name))
            want = sum(1 for t in tabs for r in t.raw for v in r if T.clean(v))
            self.assertEqual(stored, want, name)
            self.assertGreater(stored, 0, name)


class DeleteTest(unittest.TestCase):
    def test_project_deletion_removes_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = auth.connect(str(Path(tmp, "app.db")))
            docs = {}
            for p in ("gone", "kept"):
                r = db.insert_run(c, project_id=p)
                docs[p] = new_doc(c, run_id=r)["id"]
                c.execute("INSERT INTO table_cell (doc_id, tpage, tbl, row_no, col_no, page, text) VALUES (?,1,0,0,0,1,'x')",
                          (docs[p],))
            c.commit()
            jobs.delete_project_data(c, tmp, "gone")   # deletes with foreign keys OFF
            self.assertEqual([r[0] for r in c.execute("SELECT doc_id FROM table_cell")], [docs["kept"]])
            c.execute("DELETE FROM document WHERE id=?", (docs["kept"],))   # foreign keys ON: trigger clears cells first
            self.assertEqual(c.execute("SELECT COUNT(*) FROM table_cell").fetchone()[0], 0)
            c.close()


class CellsCapturedTest(unittest.TestCase):
    def test_share_of_key_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp, "r.db"))
            c = db.connect(path)
            r = db.insert_run(c)
            d = new_doc(c, "SCHEDULE_B", r)["id"]
            for col, (text, num) in enumerate([("1,450", 1450.0), ("Box culvert", None), ("12+300", None)]):
                c.execute("INSERT INTO table_cell (doc_id, tpage, tbl, row_no, col_no, page, text, num) VALUES (?,3,0,1,?,3,?,?)",
                          (d, col, text, num))
            c.commit(); c.close()
            key = [{"type": "cell", "doc_role": "SCHEDULE_B", "page": 3, "value": "1450"},          # number, commas
                   {"type": "cell", "doc_role": "SCHEDULE_B", "page": 3, "value": "box  culvert"},  # text
                   {"type": "cell", "doc_role": "SCHEDULE_B", "page": 3, "value": "12+300"},        # chainage
                   {"type": "cell", "doc_role": "SCHEDULE_B", "page": 4, "value": "1450"},          # control: other page
                   {"type": "cell", "doc_role": "SCHEDULE_A", "page": 3, "value": "1450"},          # control: other role
                   {"type": "cell", "doc_role": "SCHEDULE_B", "page": 3, "value": "1451"},          # control: not printed
                   {"type": "cell", "doc_role": "SCHEDULE_B", "page": 3, "value": "1450", "row_label": "box culvert"},  # same row
                   {"type": "cell", "doc_role": "SCHEDULE_B", "page": 3, "value": "1450", "row_label": "17"},   # control: label not in row
                   {"type": "cell", "doc_role": "COST_ESTIMATE", "sheet": "S", "cell": "B2", "value": "1450"},  # workbook
                   {"type": "discrepancy", "family": "X"}]
            got = score.cells_captured(key, path)
            self.assertEqual((got["overall"]["x"], got["overall"]["n"]), (4, 8))
            self.assertEqual((got["by_role"]["SCHEDULE_A"]["x"], got["by_role"]["SCHEDULE_A"]["n"]), (0, 1))
            self.assertIsNone(score.cells_captured([k for k in key if k.get("sheet")], path))
            # an older store without table_cell reports None, not 0
            import sqlite3
            old = str(Path(tmp, "old.db"))
            o = sqlite3.connect(old); o.execute("CREATE TABLE run (id INTEGER)"); o.commit(); o.close()
            self.assertIsNone(score.cells_captured(key, old))
            # cell_accuracy is unchanged by table_cell: no facts -> 0 named cells
            self.assertEqual(score.cell_accuracy(key, path)["overall"]["x"], 0)


if __name__ == "__main__":
    unittest.main()
