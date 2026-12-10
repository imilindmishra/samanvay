"""T-35 mutation suite on the synthetic clean package: mutants are made in a temp dir and must be detected."""
import hashlib, json, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval import mutate, mutation_score  # noqa: E402

CLEAN = ROOT / "tests" / "fixtures" / "synth_clean"
TYPES = ["M1", "M3", "M6", "M7", "M8", "M10", "M11", "M12"]


def shas(d):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(d).iterdir()) if p.is_file()}


class TestMutate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        cls.before = shas(CLEAN)
        cls.m = mutate.mutate(CLEAN, t / "a", TYPES, k=1, seed=7)
        cls.again = mutate.mutate(CLEAN, t / "b", TYPES, k=1, seed=7)
        cls.metrics = mutation_score.score(t / "a" / "manifest.json", t / "metrics.json", say=lambda *a: None)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sources_untouched_and_mutants_differ(self):
        self.assertEqual(shas(CLEAN), self.before)
        self.assertEqual(len(self.m["mutants"]), len(TYPES))
        for mu in self.m["mutants"]:
            self.assertTrue(Path(mu["path"]).is_relative_to(self.tmp.name))
            self.assertNotEqual(mu["sha256"], self.before[Path(mu["src_rel"]).name])

    def test_seeded(self):
        key = lambda m: [(x["id"], x["change"]) for x in m["mutants"]]
        self.assertEqual(key(self.m), key(self.again))

    def test_detected_on_clean_package(self):
        per = self.metrics["per_type"]
        for t in TYPES:
            self.assertEqual((per[t]["n"], per[t]["detected"]), (1, 1), t)
        self.assertLessEqual(per["M1"]["ci_low"], 1.0)
        json.dumps(self.metrics)

    def test_parse_types(self):
        self.assertEqual(mutate.parse_types("M1-M3,M10"), ["M1", "M2", "M3", "M10"])

    def test_location(self):
        f = {"ch": 12000, "locs": [{"doc": True, "page": 3, "sheet": None, "cell": None, "ch": None}]}
        self.assertTrue(mutation_score.at_location(f, {"chainages": [12080]}, 100))
        self.assertFalse(mutation_score.at_location(f, {"chainages": [13000], "page": 4}, 100))
        self.assertTrue(mutation_score.at_location(f, {"page": 3}, 100))
        x = {"ch": None, "locs": [{"doc": True, "page": None, "sheet": "S", "cell": "G15", "ch": None}]}
        self.assertTrue(mutation_score.at_location(x, {"sheet": "S", "rows": [5, 15]}, 100))
        self.assertFalse(mutation_score.at_location(x, {"sheet": "S", "rows": [5]}, 100))


if __name__ == "__main__":
    unittest.main()
