import unittest

from samanvay import chainage
from samanvay.extract import sch_a, schedtab
from tests._schedfix import rows, run


class SchATest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.st, cls.truth = run(sch_a, "01_schedule_A.pdf", "SCHEDULE_A")

    def test_stats(self):
        self.assertEqual(self.st["rows"], 35)
        self.assertEqual(self.st["rows_with_chainage_pct"], 100.0)
        self.assertEqual(self.st["identity_map"], 1)

    def test_structures(self):
        got = {int(r["ch_m"]): r for r in rows(self.c, "existing_structure")}
        self.assertEqual(len(got), len(self.truth["existing_structures"]))
        for s in self.truth["existing_structures"]:
            r = got[s["chainage_m"]]
            self.assertEqual((r["type"], r["span_text"], r["proposal"], r["_page"]),
                             (s["type"], s["span_text"], s["proposal"], s["page"]))
            self.assertEqual(r["_ch"], s["chainage_m"])        # existing = design (stated in the text)
            self.assertTrue(r["_struct"].startswith("EX-"))

    def test_junctions(self):
        got = {int(r["ch_m"]): r["type"] for r in rows(self.c, "existing_junction")}
        self.assertEqual(got, {j["chainage_m"]: j["type"] for j in self.truth["junctions"]})

    def test_stretches_and_row(self):
        got = sorted((int(r["from_m"]), int(r["to_m"]), r["lanes"]) for r in rows(self.c, "existing_stretch"))
        self.assertEqual(got, [(s["from_m"], s["to_m"], s["lanes"]) for s in self.truth["stretches"]])
        got = sorted((int(r["from_m"]), int(r["to_m"]), float(r["existing_row_m"]), float(r["proposed_row_m"]))
                     for r in rows(self.c, "existing_row"))
        self.assertEqual(got, [(r["from_m"], r["to_m"], r["existing_row_m"], r["proposed_row_m"]) for r in self.truth["row"]])

    def test_project_limits(self):
        got = {r["_struct"] or k: r for k, r in enumerate(rows(self.c, "project"))}
        vals = sorted(float(v) for r in got.values() for k, v in r.items() if k in ("start_m", "end_m"))
        self.assertEqual(vals, [self.truth["limits"]["start_m"], self.truth["limits"]["end_m"]])

    def test_resplit_keeps_text_rows_in_body(self):
        class T:  # minimal stand-in for tables.Table
            raw = [["Sr. No.", "Chainage", "Junction Type"], ["1", "11+850", "Cross Junction"]]
            header_rows, header = 2, []
        t = T()
        schedtab.resplit(t)
        self.assertEqual(t.header_rows, 1)
        self.assertEqual(chainage.parse(t.raw[1][1]).m, 11850)

    def test_bad_input_never_raises(self):
        from samanvay import db
        c = db.connect(":memory:")
        doc = c.execute("SELECT * FROM document WHERE id=?",
                        (db.insert_document(c, sha256="-", rel_path="x", role="SCHEDULE_A"),)).fetchone()
        self.assertEqual(sch_a.extract(c, doc, "/nonexistent.pdf")["not_read"], 1)


if __name__ == "__main__":
    unittest.main()
