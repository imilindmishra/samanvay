"""T-04: synthetic fixture package (synth_v1 with planted defects, synth_clean twin)."""
import hashlib, json, math, re, subprocess, sys, tempfile, unittest, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import openpyxl
import pdfplumber
import pymupdf

FX = Path(__file__).resolve().parent / "fixtures"
V1, CLEAN = FX / "synth_v1", FX / "synth_clean"
BINARY = (".pdf", ".xlsx", ".kmz")


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load(p):
    return json.loads(Path(p).read_text())


class SynthTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (V1 / "planted.json").exists():
            raise unittest.SkipTest("run tests/fixtures/make_synth.py first")
        cls.planted, cls.truth = load(V1 / "planted.json"), load(V1 / "truth.json")

    def test_planted_counts_and_fields(self):
        p = self.planted
        self.assertGreaterEqual(len(p), 30)
        self.assertGreaterEqual(len({d["family"] for d in p}), 8)
        self.assertEqual(len({d["id"] for d in p}), len(p))
        for d in p:
            for k in ("id", "family", "doc", "expected_rule", "description"):
                self.assertTrue(d.get(k), (d["id"], k))
            self.assertRegex(d["expected_rule"], r"^C\d\d$")
            self.assertTrue(any(k in d for k in ("page", "cell", "text")), d["id"])
            self.assertTrue((V1 / d["doc"]).exists(), d["doc"])
        fams = {d["family"] for d in p}
        self.assertTrue({"CHAINAGE", "STRUCTURE", "GAD", "BOQ", "GEOMETRY", "CROSS-PARAM", "EDITION"} <= fams)

    def test_clean_twin_has_no_defects(self):
        self.assertEqual(load(CLEAN / "planted.json"), [])

    def test_defect_docs_differ_from_clean(self):
        for doc in {d["doc"] for d in self.planted}:
            self.assertNotEqual(sha(V1 / doc), sha(CLEAN / doc), doc)

    def test_all_files_open(self):
        for pkg in (V1, CLEAN):
            files = load(pkg / "truth.json")["files"]
            self.assertGreaterEqual(len(files), 12)
            for name in files:
                f = pkg / name
                self.assertTrue(f.exists(), f)
                if f.suffix == ".pdf":
                    with pymupdf.open(f) as d:
                        self.assertGreater(d.page_count, 0)
                        self.assertGreater(len(d[0].get_text()), 50, f)
                elif f.suffix == ".xlsx":
                    self.assertGreater(len(openpyxl.load_workbook(f).sheetnames), 1)
                    self.assertGreater(len(openpyxl.load_workbook(f, data_only=True).sheetnames), 1)
                elif f.suffix == ".kmz":
                    with zipfile.ZipFile(f) as z:
                        ET.fromstring(z.read("doc.kml"))

    def test_manifest_covers_every_binary(self):
        man = {}
        for line in (FX / "MANIFEST.sha256").read_text().splitlines():
            h, rel = line.split(None, 1)
            man[rel.strip()] = h
        for pkg in (V1, CLEAN):
            for f in pkg.iterdir():
                if f.suffix in BINARY:
                    rel = f.relative_to(FX).as_posix()
                    self.assertEqual(man.get(rel), sha(f), rel)

    def test_regeneration_is_byte_identical(self):
        with tempfile.TemporaryDirectory() as t:
            a, b = Path(t) / "synth_v1", Path(t) / "synth_clean"
            subprocess.run([sys.executable, str(FX / "make_synth.py"), "--out", str(a), "--clean-out", str(b), "--seed", "7", "--no-manifest"],
                           check=True, capture_output=True)
            for new, old in ((a, V1), (b, CLEAN)):
                for f in old.iterdir():
                    if f.suffix in BINARY + (".json",):
                        self.assertEqual(sha(new / f.name), sha(f), f.name)

    def test_no_marker_in_text(self):
        marker = "75" + "3"
        for f in list(V1.glob("*.json")) + list(CLEAN.glob("*.json")) + list(FX.glob("*.md")):
            self.assertNotIn(marker, f.read_text(), f)

    # ---- ground truth matches the documents
    def test_schedule_b_structures_on_their_pages(self):
        b = self.truth["docs"]["02_schedule_B.pdf"]
        with pymupdf.open(V1 / "02_schedule_B.pdf") as d:
            for s in b["structures"]:
                self.assertIn(s["chainage_text"], d[s["page"] - 1].get_text(), s["key"])

    def test_continued_table_has_ruled_header_on_both_pages(self):
        ct = self.truth["docs"]["02_schedule_B.pdf"]["continued_table"]
        self.assertEqual(len(ct["pages"]), 2)
        heads = []
        with pymupdf.open(V1 / "02_schedule_B.pdf") as d, pdfplumber.open(V1 / "02_schedule_B.pdf") as pl:
            for pn in ct["pages"]:
                tabs = d[pn - 1].find_tables().tables
                self.assertTrue(tabs, pn)
                heads.append(next(t.extract()[0] for t in tabs if "Span Arrangement" in (t.extract()[0][2] or "")))
                self.assertTrue(pl.pages[pn - 1].extract_tables(), pn)
        self.assertEqual(heads[0], heads[1])

    def test_estimate_formulas_and_cached_values(self):
        e = self.truth["docs"]["11_cost_estimate.xlsx"]
        sh, cell = e["tpc_cell"].split("!")
        wf = openpyxl.load_workbook(V1 / "11_cost_estimate.xlsx")
        wv = openpyxl.load_workbook(V1 / "11_cost_estimate.xlsx", data_only=True)
        self.assertTrue(str(wf[sh][cell].value).startswith("="))
        self.assertAlmostEqual(wv[sh][cell].value, e["tpc_rs"], places=0)
        self.assertEqual(wf["Mes-MCW"].sheet_state, "hidden")
        err = e["errors"][0]
        self.assertEqual(wv[err["sheet"]][err["cell"]].value, "#REF!")
        ov = e["overrides"][0]
        self.assertFalse(str(wf[ov["sheet"]][ov["cell"]].value).startswith("="))
        clean = load(CLEAN / "truth.json")["docs"]["11_cost_estimate.xlsx"]
        self.assertEqual((clean["errors"], clean["overrides"], clean["duplicates"]), ([], [], []))

    def test_curve_report_radii(self):
        cr = self.truth["docs"]["12_curve_report.xlsx"]
        ws = openpyxl.load_workbook(V1 / "12_curve_report.xlsx")["HCR"]
        for c in cr["curves"]:
            self.assertAlmostEqual(float(ws[f"E{c['row']}"].value.rstrip("m")), c["radius_m"])

    def test_gad_sheets_carry_two_tokens(self):
        with pymupdf.open(V1 / "08_gad_structures.pdf") as d:
            for s in self.truth["docs"]["08_gad_structures.pdf"]["sheets"]:
                txt = d[s["page"] - 1].get_text()
                self.assertIn(f"SPAN ARRANGEMENT : {s['nspans']} x {s['span_m']:.3f} m", txt)
                self.assertIn(f"OVERALL LENGTH = {s['total_length_m'] * 1000:.0f}", txt)
                self.assertIn(f"AT CH. {s['chainage_text']}", txt)
                self.assertIn(f"CH. {s['chainage_text']}", txt.split("ELEVATION")[-1])

    def test_kmz_centreline_length(self):
        for pkg in (V1, CLEAN):
            k = load(pkg / "truth.json")["docs"]["13_alignment.kmz"]
            with zipfile.ZipFile(pkg / "13_alignment.kmz") as z:
                root = ET.fromstring(z.read("doc.kml"))
            ns = {"k": "http://www.opengis.net/kml/2.2"}
            pm = next(p for p in root.iter("{%s}Placemark" % ns["k"]) if p.findtext("k:name", namespaces=ns) == k["centreline_placemark"])
            total = 0.0
            for c in pm.iter("{%s}coordinates" % ns["k"]):
                pts = [tuple(map(float, t.split(",")[:2])) for t in c.text.split()]
                for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                    dx = (x2 - x1) * 111320 * math.cos(math.radians(y1)); dy = (y2 - y1) * 110540
                    total += math.hypot(dx, dy)
            self.assertAlmostEqual(total, k["centreline_length_m"] - k["gap_m"], delta=0.01 * k["centreline_length_m"])

    def test_tcs_schedule_clean_is_contiguous(self):
        rows = load(CLEAN / "truth.json")["docs"]["05_tcs_schedule.pdf"]["rows"]
        self.assertEqual(rows[0]["from_m"], 10000)
        self.assertEqual(rows[-1]["to_m"], 40000)
        for a, b in zip(rows, rows[1:]):
            self.assertEqual(a["to_m"], b["from_m"])
        self.assertTrue(all(r["to_m"] - r["from_m"] == r["length_m"] for r in rows))


if __name__ == "__main__":
    unittest.main()
