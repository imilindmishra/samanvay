"""Loop 2 (P): tools/human_check.py blind check pack on the synthetic reviewed run (tests/synth_run.py) plus extra
synthetic findings over several families: page + CSVs, sample size, blind page, kappa on identical answers,
refusal of a public output folder."""
import csv, json, sys, tempfile, unittest
from pathlib import Path

from samanvay import db, evidence_store
from tests import synth_run

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import human_check as H  # noqa: E402


class HumanCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        cls.dbp = t / "x.db"
        c = db.connect(cls.dbp)
        fx = synth_run.build(c)
        cls.rid, cls.small = fx["run"], fx["open"]
        evidence_store.prerender(c, cls.rid, synth_run.SYNTH, evidence_store.run_dir_for(cls.dbp, cls.rid))
        # a second run with 30 findings over 6 families and 4 severities (evidence: the facts of the first run)
        fact = c.execute("SELECT fact_id FROM evidence LIMIT 1").fetchone()[0]
        cls.big = db.insert_run(c)
        sevs = ("Critical", "Major", "Minor", "Advisory")
        for i in range(6):
            db.insert_rule(c, id=f"Z{i}", family=f"FAM{i}", version="1", clause_ids=[], title=f"Synthetic rule {i}",
                           params_json="{}")
        for k in range(30):
            fid = db.insert_finding(c, run_id=cls.big, rule_id=f"Z{k % 6 if k < 24 else 0}", status="FINDING",
                                    severity=sevs[k % 4], message=f"synthetic finding {k}", observed_value="1",
                                    required_value="2", action="Correct it.", confidence=0.9)
            db.insert_evidence(c, finding_id=fid, fact_id=fact, side=None)
        c.commit()
        cls.adj = t / "adj.jsonl"
        ids = [r[0] for r in c.execute("SELECT id FROM finding WHERE status='FINDING'")]
        cls.adj.write_text("\n".join(json.dumps({"finding_id": i, "verdict": "FP" if i % 3 == 0 else "TP",
                                                 "reason": "synthetic"}) for i in ids))
        c.close()
        cls.out = t / "private" / "hc"

    def build(self, run, sub, **kw):
        return H.build(self.dbp, run, self.adj, self.out / sub, **kw)

    def key(self, sub):
        with open(self.out / sub / H.KEY, newline="") as f:
            return list(csv.DictReader(f))

    def test_pack_of_twenty_stratified(self):
        s = self.build(self.big, "big")
        self.assertEqual(s["findings"], 20)
        page = (self.out / "big" / H.PAGE).read_text()
        with open(self.out / "big" / H.SHEET, newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 20)
        self.assertEqual(list(rows[0]), ["finding_id", "rule", "severity", "message", "sources",
                                         "your_verdict (RIGHT/WRONG/UNSURE)", "note"])
        self.assertEqual({r["rule"] for r in rows}, {f"Z{i}" for i in range(6)})   # every family represented
        self.assertEqual({r["severity"] for r in rows}, {"Critical", "Major", "Minor", "Advisory"})
        self.assertIn("Machine-generated: pending officer review", page)
        self.assertIn("Download my answers (CSV)", page)
        self.assertEqual(page.count('type="radio"'), 60)
        self.assertNotIn("fetch(", page)
        self.assertNotIn("http", page.split("<script>")[1])   # answers are saved in the page, never sent
        # same seed, same sample; another seed, another sample
        self.assertEqual(self.build(self.big, "again")["findings"], 20)
        self.assertEqual(self.key("big"), self.key("again"))
        self.build(self.big, "seed9", seed=9)
        self.assertNotEqual([r["finding_id"] for r in self.key("big")], [r["finding_id"] for r in self.key("seed9")])

    def test_all_when_fewer_blind_and_images(self):
        s = self.build(self.rid, "small")
        self.assertEqual(s["findings"], len(self.small))
        self.assertGreater(s["images"], 0)
        page = (self.out / "small" / H.PAGE).read_text()
        self.assertIn("data:image/png;base64,", page)
        self.assertIn("Schedule", page)   # a source reference names the document role
        key = self.key("small")
        self.assertLessEqual({r["agent_verdict"] for r in key}, {"RIGHT", "WRONG"})
        for word in ("agent", "RIGHT,", "WRONG,", '"TP"', '"FP"', ">TP<", ">FP<", "synthetic\""):
            self.assertNotIn(word, page)   # blind: no agent verdict or reason in the page

    def test_compare_identical_answers(self):
        self.build(self.big, "cmp")
        key = self.key("cmp")
        ans = self.out / "cmp" / "answers.csv"
        with open(ans, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["finding_id", "your_verdict", "note"])
            w.writerows([r["finding_id"], r["agent_verdict"].lower(), ""] for r in key)
        agree, n, kap = H.compare(ans, self.out / "cmp" / H.KEY)
        self.assertEqual((agree, n, kap), (20, 20, 1.0))
        self.assertEqual({r["agent_verdict"] for r in key}, {"RIGHT", "WRONG"})
        with open(ans, "w", newline="") as f:   # every answer flipped: no agreement
            w = csv.writer(f)
            w.writerow(["finding_id", "your_verdict", "note"])
            w.writerows([r["finding_id"], "WRONG" if r["agent_verdict"] == "RIGHT" else "RIGHT", ""] for r in key)
        agree, n, kap = H.compare(ans, self.out / "cmp" / H.KEY)
        self.assertEqual((agree, n), (0, 20))
        self.assertLess(kap, 0)

    def test_refuses_public_path(self):
        pub = Path(self.tmp.name) / "public" / "hc"
        with self.assertRaises(SystemExit):
            H.build(self.dbp, self.big, self.adj, pub)
        self.assertFalse(pub.exists())
        self.assertEqual(H.build(self.dbp, self.big, self.adj, pub, allow_public=True)["findings"], 20)


if __name__ == "__main__":
    unittest.main()
