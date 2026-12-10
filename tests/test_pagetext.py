import unittest
from samanvay.extract_all import fixture_db


class PageTextTest(unittest.TestCase):
    def test_pages_stored(self):
        c, _ = fixture_db("synth_v1")
        n = c.execute("select count(*) from fact where entity='page' and attribute='text'").fetchone()[0]
        roles = {r[0] for r in c.execute("select distinct source_role from fact where entity='page'")}
        self.assertGreater(n, 10)
        self.assertIn("SCHEDULE_B", roles)
        self.assertIn("MAIN_REPORT", roles)


if __name__ == "__main__":
    unittest.main()
