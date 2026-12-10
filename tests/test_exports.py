"""T-31 exports: files open (openpyxl, zipfile, fitz), carry the machine-generated label and the officer decisions;
--final keeps officer-accepted/modified findings only. Synthetic data only (tests/synth_run.py on synth_v1)."""
import csv, io, re, tempfile, unittest, zipfile
from pathlib import Path

import openpyxl
import pymupdf

from samanvay import LABEL, __main__ as cli, audit, db, exports
from tests import synth_run


def pdf_text(page):  # Story text is shaped with ligatures (ﬃ); expand them as PDF viewers do for search
    return page.get_text(flags=pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES).replace("\n", " ")


def docx_text(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode()
    return " ".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


class ExportsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        cls.dbp = t / "x.db"
        c = db.connect(cls.dbp)
        cls.fx = synth_run.build(c)
        cls.f = cls.fx["open"]  # [Major cross-doc, Critical cell, Minor, Advisory]
        audit.append_review(c, cls.f[0], "officer1", "ACCEPT")
        audit.append_review(c, cls.f[1], "officer1", "MODIFY", exports.modify_reason("Span 12 m differs from 10 m",
                                                                                    "reworded"), "Major")
        audit.append_review(c, cls.f[2], "officer1", "REJECT", "Wrong extraction")
        audit.append_review(c, cls.f[3], "officer1", "NOTE", "check later")
        cls.c, cls.run_dir = c, t / "runs" / str(cls.fx["run"])
        cls.draft = exports.export_all(c, cls.fx["run"], t / "draft", run_dir=cls.run_dir, input_root=synth_run.SYNTH)
        cls.final = exports.export_all(c, cls.fx["run"], t / "final", accepted_only=True, run_dir=cls.run_dir)

    @classmethod
    def tearDownClass(cls):
        cls.c.close()
        cls.tmp.cleanup()

    def obs(self, i):
        return exports.obs_id(self.f[i])

    def test_register_xlsx(self):
        wb = openpyxl.load_workbook(self.draft["xlsx"])
        ws = wb["Observations"]
        self.assertIn(LABEL, ws["A2"].value)
        self.assertIn("DRAFT", ws["A1"].value)
        hdr = [c.value for c in ws[4]]
        for col in ("Obs ID", "Value in DPR", "Suggested compliance action", "Consultant compliance", "NHAI remark",
                    "Officer verdict", "Label"):
            self.assertIn(col, hdr)
        rows = [dict(zip(hdr, [c.value for c in r])) for r in ws.iter_rows(min_row=5) if r[0].value]
        self.assertEqual(len(rows), 4)  # FINDING rows only, rejected kept (with its status) in the draft
        self.assertTrue(all(r["Label"] == LABEL for r in rows))
        by = {r["Obs ID"]: r for r in rows}
        self.assertEqual((by[self.obs(1)]["Severity"], by[self.obs(1)]["Observation (deficiency)"]),
                         ("Major", "Span 12 m differs from 10 m"))  # officer's modification applied
        self.assertTrue(by[self.obs(2)]["Review status"].startswith("Rejected by officer1"))
        self.assertEqual(by[self.obs(3)]["Officer verdict"], "Pending")  # a NOTE does not decide
        self.assertIsNone(by[self.obs(0)]["Consultant compliance"])
        self.assertEqual(ws.data_validations.dataValidation[0].formula1, '"Pending,Accept,Modify,Reject"')
        self.assertEqual(ws.freeze_panes, "C5")
        self.assertIn("Coverage", wb.sheetnames)
        final = openpyxl.load_workbook(self.final["xlsx"])["Observations"]
        ids = [r[1].value for r in final.iter_rows(min_row=5) if r[0].value]
        self.assertEqual(sorted(ids), [self.obs(0), self.obs(1)])  # accepted + modified only

    def test_letter_docx(self):
        for path in (self.draft["docx"], self.final["docx"]):
            with zipfile.ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                self.assertIn("[Content_Types].xml", z.namelist())
            txt = docx_text(path)
            self.assertIn(LABEL, txt)
            self.assertIn("Subject:", txt)
            self.assertNotIn(self.obs(2), txt)  # rejected findings never go into a letter
        self.assertIn("DRAFT", docx_text(self.draft["docx"]))
        self.assertIn(self.obs(3), docx_text(self.draft["docx"]))
        final = docx_text(self.final["docx"])
        self.assertNotIn("DRAFT", final)
        self.assertNotIn(self.obs(3), final)
        self.assertIn("Span 12 m differs from 10 m", final)
        self.assertNotRegex(final, r"\b(SCHEDULE_[A-D]|COST_ESTIMATE|MAIN_REPORT|PLAN_PROFILE)\b")  # document names, not codes

    def test_letter_groups_repeated_rule(self):
        c = db.connect(Path(self.tmp.name) / "g.db")
        db.insert_rule(c, id="SYN-G", family="GEOMETRY", version="1", title="Gradient check")
        run = db.insert_run(c, project_id=None)
        ids = [db.insert_finding(c, run_id=run, rule_id="SYN-G", status="FINDING", severity="Minor", confidence=1,
                                 message=f"Gradient {i} % differs", action=f"fix {i}") for i in range(exports.GROUP_MIN)]
        c.commit()
        txt = docx_text(exports.to_docx(c, run, Path(self.tmp.name) / "g.docx"))
        self.assertIn(f"Gradient check — {exports.GROUP_MIN} observations of the same kind", txt)
        self.assertTrue(all(exports.obs_id(i) in txt for i in ids))     # every observation still listed
        self.assertIn("compliance: fix 3", txt)
        c.close()

    def test_summary_pdf(self):
        d = pymupdf.open(self.draft["pdf"])
        txt = " ".join(pdf_text(p) for p in d)
        self.assertEqual(len(d), 1)
        self.assertIn(LABEL, txt)
        self.assertIn("Committee summary", txt)
        self.assertIn("officer1", txt)
        self.assertIn("Not verifiable", txt)
        d.close()
        d = pymupdf.open(self.final["pdf"])
        self.assertIn("officer-accepted", pdf_text(d[0]))
        d.close()

    def test_coverage_csv(self):
        rows = list(csv.DictReader(open(self.draft["csv"], encoding="utf-8")))
        self.assertTrue(any(r["kind"] == "document" for r in rows))
        self.assertEqual(sorted(r["id"] for r in rows if r["kind"] == "rule"), ["C01", "C04", "C08"])
        self.assertTrue(all(r["label"] == LABEL for r in rows))

    def test_evidence_pack(self):
        with zipfile.ZipFile(self.draft["zip"]) as z:
            names = z.namelist()
            self.assertIn(LABEL, z.read("README.txt").decode())
            idx = list(csv.DictReader(io.StringIO(z.read("index.csv").decode())))
            png = next(n for n in names if n.startswith(self.obs(0) + "/") and n.endswith(".png"))
            self.assertTrue(z.read(png).startswith(b"\x89PNG"))
        self.assertEqual(len([n for n in names if n.startswith(self.obs(0) + "/")]), 2)  # both sides
        self.assertTrue(any(n.startswith(self.obs(1) + "/") and n.endswith(".html") for n in names))  # cell card
        self.assertIn(exports.obs_id(self.fx["nv"]), {r["obs_id"] for r in idx})
        with zipfile.ZipFile(self.final["zip"]) as z:  # final pack: accepted/modified only, from the pre-rendered manifests
            self.assertEqual({n.split("/")[0] for n in z.namelist() if "/" in n}, {self.obs(0), self.obs(1)})

    def test_cli(self):
        out = Path(self.tmp.name) / "cli"
        self.assertEqual(cli.main(["export", "--db", str(self.dbp), "--run", str(self.fx["run"]), "--out", str(out),
                                   "--formats", "csv,docx", "--final"]), 0)
        self.assertEqual(sorted(p.suffix for p in out.iterdir()), [".csv", ".docx"])
        self.assertEqual(cli.main(["evidence", "--db", str(self.dbp), "--run", str(self.fx["run"]),
                                   "--input", str(synth_run.SYNTH)]), 0)


if __name__ == "__main__":
    unittest.main()
