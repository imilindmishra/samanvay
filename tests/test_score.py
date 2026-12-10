import contextlib, io, json, tempfile, unittest
from pathlib import Path

from eval import report, score as S

# Synthetic key: 3 blind STRUCTURE items, 1 adjudicated (not counted for recall), 1 blind CHAINAGE item.
KEY = [
    {"key_id": "K1", "family": "STRUCTURE", "attribute": "span_arrangement", "source": "blind",
     "locations": [{"doc_role": "SCHEDULE_B", "page": 23, "chainage_m": 34250}]},
    {"key_id": "K2", "family": "STRUCTURE", "attribute": "span_arrangement", "source": "blind",
     "locations": [{"doc_role": "SCHEDULE_B", "page": 24, "chainage_m": 41000}]},
    {"key_id": "K3", "family": "STRUCTURE", "attribute": "width", "source": "blind",
     "locations": [{"struct": "MJB@50000", "chainage_m": 50000}]},
    {"key_id": "K4", "family": "STRUCTURE", "attribute": "width", "source": "adjudicated",
     "locations": [{"chainage_m": 60000}]},
    {"key_id": "K5", "family": "CHAINAGE", "attribute": "project_length", "source": "blind",
     "locations": [{"doc_role": "MAIN_REPORT", "page": 5}]},
]
RUN = [
    # TP: chainage within 50 m of K1
    {"finding_id": 1, "family": "STRUCTURE", "attribute": "span_arrangement", "status": "FINDING",
     "severity": "Major", "chainage_m": 34290, "locations": [{"doc_role": "COST_ESTIMATE", "page": 7}]},
    # duplicate of K1 (same doc role + page) -> FP
    {"finding_id": 2, "family": "STRUCTURE", "attribute": "span_arrangement", "status": "FINDING",
     "severity": "Critical", "locations": [{"doc_role": "SCHEDULE_B", "page": 23}]},
    # TP: same structure id as K3
    {"finding_id": 3, "family": "STRUCTURE", "attribute": "width", "status": "FINDING", "severity": "Major",
     "struct": "MJB@50000", "locations": []},
    # wrong attribute at K2's location -> FP (no match)
    {"finding_id": 4, "family": "STRUCTURE", "attribute": "width", "status": "FINDING", "severity": "Critical",
     "chainage_m": 41000, "locations": []},
    # chainage 51 m away from K2 -> no match -> FP
    {"finding_id": 5, "family": "STRUCTURE", "attribute": "span_arrangement", "status": "FINDING",
     "severity": "Minor", "chainage_m": 41051, "locations": []},
    {"finding_id": 6, "family": "STRUCTURE", "attribute": "width", "status": "NOT_VERIFIABLE", "locations": []},
    {"finding_id": 7, "family": "STRUCTURE", "attribute": "width", "status": "PASS", "locations": []},
    {"finding_id": 8, "family": "CHAINAGE", "attribute": "project_length", "status": "FINDING", "severity": "Major",
     "locations": [{"doc_role": "MAIN_REPORT", "page": 5}]},
]


class ScoreTest(unittest.TestCase):
    def test_wilson_known_values(self):
        for (x, n), (lo, hi) in {(2, 4): (0.1500, 0.8500), (0, 10): (0.0, 0.2775), (10, 10): (0.7225, 1.0),
                                 (8, 10): (0.4902, 0.9433)}.items():
            a, b = S.wilson(x, n)
            self.assertAlmostEqual(a, lo, places=4); self.assertAlmostEqual(b, hi, places=4)
        self.assertEqual(S.wilson(0, 0), (None, None))

    def test_matching_rule(self):
        pairs, dups = S.match([r for r in RUN if r["status"] == "FINDING"], KEY)
        self.assertEqual(pairs, {1: "K1", 3: "K3", 8: "K5"})
        self.assertEqual(dups, {2})
        self.assertTrue(S.matches({"family": "X", "attribute": "a", "chainage_m": 1050}, {"family": "X",
                        "attribute": "a", "locations": [{"chainage_m": 1000}]}))
        self.assertFalse(S.matches({"family": "X", "attribute": "a", "chainage_m": 1051}, {"family": "X",
                         "attribute": "a", "locations": [{"chainage_m": 1000}]}))

    def test_exact_precision_recall_key_match(self):
        m = S.score(KEY, RUN)
        st = m["families"]["STRUCTURE"]
        self.assertEqual((st["precision"]["x"], st["precision"]["n"]), (2, 5))
        self.assertEqual((st["recall"]["x"], st["recall"]["n"]), (2, 3))
        self.assertAlmostEqual(st["f1"], 2 * 0.4 * (2 / 3) / (0.4 + 2 / 3))
        self.assertEqual(st["false_critical"], 2)
        self.assertEqual((st["abstention"]["x"], st["abstention"]["n"]), (1, 7))
        lo, hi = S.wilson(2, 5)
        self.assertAlmostEqual(st["precision"]["ci_low"], lo); self.assertAlmostEqual(st["precision"]["ci_low"], 0.1176, 4)
        self.assertAlmostEqual(st["precision"]["ci_high"], 0.7693, 4)
        ov = m["overall"]
        self.assertEqual((ov["precision"]["x"], ov["precision"]["n"], ov["recall"]["x"], ov["recall"]["n"]),
                         (3, 6, 3, 4))
        self.assertEqual(m["duplicates"], 1)

    def test_precision_from_adjudication(self):
        adj = [{"finding_id": 1, "verdict": "TP"}, {"finding_id": 2, "verdict": "FP"},
               {"finding_id": 3, "verdict": "TP"}, {"finding_id": 4, "verdict": "UNSURE"},
               {"finding_id": 5, "verdict": "TP"}]
        st = S.score(KEY, RUN, adj)["families"]["STRUCTURE"]
        self.assertEqual((st["precision"]["x"], st["precision"]["n"]), (3, 4))
        self.assertEqual((st["unsure"], st["false_critical"]), (1, 1))
        self.assertEqual((st["recall"]["x"], st["recall"]["n"]), (2, 3))

    def test_cli_and_report(self):
        d = Path(tempfile.mkdtemp())
        for name, rows in (("key.jsonl", KEY), ("run.jsonl", RUN)):
            (d / name).write_text("".join(json.dumps(r) + "\n" for r in rows))
        with contextlib.redirect_stdout(io.StringIO()):
            rc = S.main(["--key", str(d / "key.jsonl"), "--run", str(d / "run.jsonl"),
                         "--out", str(d / "m.json")])
        self.assertEqual(rc, 0)
        md = report.table(json.loads((d / "m.json").read_text()), "agent-labelled (independent subagent)")
        self.assertIn("| STRUCTURE | 2/5 = 40.0% (95% CI 11.8–76.9%)", md)
        self.assertIn("agent-labelled (independent subagent)", md)


if __name__ == "__main__":
    unittest.main()


class CellValueMatch(unittest.TestCase):
    def test_same(self):
        _same = S._same
        self.assertTrue(_same("171+950", 171950))        # chainage vs metres
        self.assertTrue(_same("1,025", 1025.0))          # thousands separator
        self.assertTrue(_same("30.9265", 30.92650001))
        self.assertTrue(_same(" LHS ", "lhs"))
        self.assertFalse(_same("2 x 0.9", "0.9"))
        self.assertFalse(_same("", None))
