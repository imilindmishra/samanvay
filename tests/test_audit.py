"""T-30: hash-chained review log and verifier (synthetic rows)."""
import contextlib, io, sqlite3, tempfile, unittest
from pathlib import Path

from samanvay import audit, db


def seeded(path, n=5):
    c = db.connect(path)
    db.insert_rule(c, id="SYN-1", family="structures", version="1")
    run = db.insert_run(c, project_id="p")
    fid = db.insert_finding(c, run_id=run, rule_id="SYN-1", status="FINDING", severity="Major")
    c.commit()
    ids = [audit.append_review(c, fid, "officer1", v, reason=f"r{i}")
           for i, v in enumerate(["ACCEPT", "NOTE", "MODIFY", "REJECT", "ACCEPT"][:n])]
    return c, ids


class AuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "a.db")
        self.c, self.ids = seeded(self.path)

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def raw(self):
        """Raw connection with the append-only triggers dropped (an attacker with file access)."""
        r = sqlite3.connect(self.path)
        r.execute("DROP TRIGGER review_no_update")
        r.execute("DROP TRIGGER review_no_delete")
        return r

    def test_chain_ok(self):
        self.assertEqual(audit.verify(self.c), (True, 5, None))
        rows = self.c.execute("SELECT prev_hash, hash FROM review ORDER BY id").fetchall()
        self.assertEqual(rows[0][0], "")
        self.assertTrue(all(rows[i][0] == rows[i - 1][1] for i in range(1, len(rows))))

    def test_triggers_block_edits(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.c.execute("UPDATE review SET verdict='REJECT' WHERE id=?", (self.ids[1],))
        with self.assertRaises(sqlite3.DatabaseError):
            self.c.execute("DELETE FROM review WHERE id=?", (self.ids[1],))

    def test_tampered_value_detected(self):
        r = self.raw()
        r.execute("UPDATE review SET verdict='REJECT' WHERE id=?", (self.ids[2],))
        r.commit(); r.close()
        self.assertEqual(audit.verify(db.connect(self.path)), (False, 2, self.ids[2]))

    def test_rehashed_row_breaks_next_link(self):
        r = self.raw()
        row = dict(zip(audit.FIELDS, r.execute(f"SELECT {','.join(audit.FIELDS)} FROM review WHERE id=?",
                                                (self.ids[1],)).fetchone()))
        row["reason"] = "rewritten"
        prev = r.execute("SELECT prev_hash FROM review WHERE id=?", (self.ids[1],)).fetchone()[0]
        r.execute("UPDATE review SET reason=?, hash=? WHERE id=?", ("rewritten", audit.row_hash(prev, row), self.ids[1]))
        r.commit(); r.close()
        self.assertEqual(audit.verify(db.connect(self.path))[2], self.ids[2])

    def test_deleted_row_detected(self):
        r = self.raw()
        r.execute("DELETE FROM review WHERE id=?", (self.ids[3],))
        r.commit(); r.close()
        self.assertEqual(audit.verify(db.connect(self.path))[2], self.ids[4])

    def test_cli(self):
        from samanvay.__main__ import main
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["verify-audit", "--db", self.path]), 0)
        self.assertEqual(out.getvalue().strip(), "ok=1 rows=5")
        r = self.raw()
        r.execute("UPDATE review SET officer='someone' WHERE id=?", (self.ids[0],))
        r.commit(); r.close()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["verify-audit", "--db", self.path]), 1)
        self.assertEqual(out.getvalue().strip(), f"ok=0 rows=0 bad_id={self.ids[0]}")


if __name__ == "__main__":
    unittest.main()
