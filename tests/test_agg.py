import io, os, tempfile, unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from samanvay import agg


class AggTest(unittest.TestCase):
    def run_agg(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = agg.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def test_selftest_and_expect(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(3):
                Path(d, f"f{i}.bin").write_bytes(b"x" * 10)
            rc, out, _ = self.run_agg("selftest", "--sample", d, "--expect", "files==3")
            self.assertEqual(rc, 0)
            self.assertIn("files=3", out)
            for line in out.strip().splitlines():
                self.assertRegex(line, r"^[a-z0-9_]+=[-0-9.a-z]+$")
            rc, _, err = self.run_agg("selftest", "--sample", d, "--expect", "files>=4")
            self.assertEqual(rc, 1)
            self.assertIn("EXPECT FAILED", err)

    def test_rejects_strings(self):
        self.assertEqual(agg.check_value("r", "SCHEDULE_B"), "SCHEDULE_B")
        self.assertEqual(agg.check_value("f", "F07"), "F07")
        with self.assertRaises(ValueError):
            agg.check_value("t", "some raw text")
        with self.assertRaises(ValueError):
            agg.check_value("f", "F16")

    def test_spotcheck(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, "s.csv")
            p.write_text("task,row_id,ok,reason\nT-08,1,1,\nT-08,2,0,x\nT-09,1,1,\n")
            rc, out, _ = self.run_agg("spotcheck", "--sample", d, "--labels", str(p), "--task", "T-08",
                                      "--expect", "ok_pct>=50")
            self.assertEqual(rc, 0)
            self.assertIn("total=2", out)

    def test_bad_expect(self):
        with self.assertRaises(ValueError):
            agg.parse_expect("files=3")


if __name__ == "__main__":
    unittest.main()
