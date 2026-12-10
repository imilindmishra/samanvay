import sqlite3, unittest
import samanvay.db as d


class DbTest(unittest.TestCase):
    def setUp(self):
        self.c = d.connect(":memory:")

    def test_tables(self):
        self.assertEqual(d.tables(self.c), sorted(["run", "document", "page", "extract", "fact", "rule", "finding",
                                                   "rule_stat", "evidence", "review", "table_cell"]))

    def test_provenance_chain(self):
        c = self.c
        run = d.insert_run(c, project_id="p", started="t")
        doc = d.insert_document(c, run_id=run, sha256="x", rel_path="a.pdf", role="SCHEDULE_B", pages=2)
        d.insert_page(c, doc_id=doc, no=1, w=1, h=1, text_chars=10, kind="text")
        fid = d.add_fact(c, doc, "structure", "span_m", 30, page=1, bbox=[0, 0, 1, 1], chainage_m=12500,
                         source_role="SCHEDULE_B")
        d.insert_rule(c, id="C03", family="structure", version="1", clause_ids=["SP84-1"], params_json={})
        f = d.insert_finding(c, run_id=run, rule_id="C03", status="FINDING", severity="Major", message="m")
        d.insert_evidence(c, finding_id=f, fact_id=fid, side="A")
        rows = d.facts_for(c, "structure", "span_m")
        self.assertEqual(rows[0]["key_chainage_m"], 12500)
        self.assertEqual(rows[0]["doc_role"], "SCHEDULE_B")
        self.assertEqual(rows[0]["page"], 1)
        lab = c.execute("select label from finding").fetchone()[0]
        self.assertEqual(lab, "Machine-generated: pending officer review")

    def test_bad_status_and_fk(self):
        with self.assertRaises(sqlite3.IntegrityError):
            d.insert_finding(self.c, run_id=999, rule_id="x", status="FINDING")
        run = d.insert_run(self.c)
        d.insert_rule(self.c, id="R")
        with self.assertRaises(sqlite3.IntegrityError):
            d.insert_finding(self.c, run_id=run, rule_id="R", status="MAYBE")

    def test_review_append_only(self):
        c = self.c
        run = d.insert_run(c); d.insert_rule(c, id="R")
        f = d.insert_finding(c, run_id=run, rule_id="R", status="FINDING")
        d.insert_review(c, finding_id=f, officer="o", verdict="ACCEPT", ts="t", hash="h")
        with self.assertRaises(sqlite3.DatabaseError):
            c.execute("update review set verdict='REJECT'")
        with self.assertRaises(sqlite3.DatabaseError):
            c.execute("delete from review")


if __name__ == "__main__":
    unittest.main()
