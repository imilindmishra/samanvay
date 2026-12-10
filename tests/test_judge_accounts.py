"""T-54 judge accounts: random passwords only in the credentials file, viewers in 'NHAI sample', nightly sandbox reset."""
import io, os, sys, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path

from samanvay.web import auth

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import judge_accounts as ja  # noqa: E402


class JudgeAccountsTest(unittest.TestCase):
    def test_new_apply_reset(self):
        with tempfile.TemporaryDirectory() as d:
            creds, dbp = Path(d) / "creds.txt", str(Path(d) / "app.db")
            out = io.StringIO()
            with redirect_stdout(out):
                ja.main(["--new", str(creds)])
            rows = ja.parse(creds.read_text())
            self.assertEqual(len(rows), 3)
            self.assertEqual(os.stat(creds).st_mode & 0o777, 0o600)
            self.assertFalse(any(pw in out.getvalue() for _, pw in rows))   # never printed
            with self.assertRaises(SystemExit):
                ja.new(creds)                                                # never overwritten
            c = auth.connect(dbp)
            self.assertEqual(ja.apply(c, rows), {"viewers": 3, "project": "nhai-sample"})
            ja.apply(c, rows)                                                # re-run is idempotent
            for name, pw in rows:
                u = auth.authenticate(c, name, pw)
                self.assertEqual(u["role"], "viewer")
                self.assertTrue(auth.is_member(c, "nhai-sample", u))
            self.assertEqual(c.execute("SELECT visibility FROM project WHERE id='nhai-sample'").fetchone()[0], "private")
            c.execute("PRAGMA foreign_keys = OFF")
            c.execute("INSERT INTO sandbox_review (finding_id, officer, verdict, ts, hash) VALUES (1,'judge1','ACCEPT','t','h')")
            c.commit()
            self.assertEqual(ja.reset_sandbox(c), {"sandbox_reset": 1})
            self.assertEqual(c.execute("SELECT COUNT(*) FROM sandbox_review").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
