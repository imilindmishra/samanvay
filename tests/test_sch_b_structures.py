import io, json, tempfile, unittest
from contextlib import redirect_stdout
from pathlib import Path

from samanvay import agg, db
from samanvay.extract import sch_b

FIX = Path(__file__).parent / "fixtures"
PDF = "02_schedule_B.pdf"


def truth(pkg):
    return {s["key"]: s for s in json.loads((FIX / pkg / "truth.json").read_text())["docs"][PDF]["structures"]}


class Parsers(unittest.TestCase):
    def test_spans(self):
        cases = {"3x30": [(3, 30.0)], "1 x 12.0 m": [(1, 12.0)], "2 @ 25": [(2, 25.0)], "1 x 1.2 dia": [(1, 1.2)],
                 "4x30 + 4x35 + 4x30": [(4, 30.0), (4, 35.0), (4, 30.0)], "1/3.0/3.0": [(1, 3.0)],
                 "1 x 3.0": [(1, 3.0)], "12.0": [(1, 12.0)], "-": [], "": []}
        for text, want in cases.items():
            self.assertEqual(sch_b.parse_spans(text), want, text)
        self.assertEqual(sch_b.arrangement([(4, 30.0), (4, 35.0)]), "4x30+4x35")
        self.assertEqual(sch_b.arrangement([(1, 1.2)]), "1x1.2")

    def test_values(self):
        self.assertEqual(sch_b.width("2 x 12.775"), 25.55)
        self.assertEqual(sch_b.width("24.50"), 24.5)
        self.assertEqual(sch_b.skew("12o"), 12.0)
        self.assertEqual(sch_b.skew("-"), 0.0)
        self.assertEqual(sch_b.disposition("New Construction"), "new")
        self.assertEqual(sch_b.disposition("", "Existing bridges proposed for reconstruction"), "reconstruct")
        self.assertIsNone(sch_b.disposition("", "2.9.3 Light Vehicle Underpasses (LVUP)"))

    def test_section_kind(self):
        k = sch_b.section_kind
        self.assertEqual(k(["2.9.2 Vehicle Underpasses (VUP)"]), "VUP")
        self.assertEqual(k(["2.9.3 Light Vehicle Underpasses (LVUP)"]), "LVUP")
        self.assertEqual(k(["Existing bridges proposed for reconstruction as new structures:", "Minor Bridge"]), "MNB")
        self.assertEqual(k(["Existing pipe culverts shall be converted into box culverts as per clause",
                            "7.2.8. Apart from this, additional pipe culverts shall be provided at:"]), "PIPE")
        self.assertEqual(k(["7.1 Bridges and culverts", "7.1.1 Width of the carriageway of new bridges:"]), None)
        self.assertEqual(k(["7.7 A summary of Culverts, Bridges and Structures shall be presented as follows:"]),
                         "summary")

    def test_align_labels(self):
        # merged header: values sit one column left of their label
        labels = ["Sr", "", "Chainage", "", "Skew", "Nos.", "", "x", "", "Span (m)", "", "", "Clearance (m)"]
        body = [["1", "117+960", "", "", "-", "1", "", "x", "3.0", "", "", "3.0", ""]]
        lab = sch_b.align_labels(labels, body)
        self.assertEqual(lab[8], "Span (m)")
        self.assertEqual(lab[11], "Clearance (m)")
        self.assertEqual(lab[4], "Skew")


class SynthStructures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.res = {pkg: sch_b.parse(FIX / pkg / PDF) for pkg in ("synth_v1", "synth_clean")}

    def recs(self, pkg):
        return {r["struct"]: r for r in self.res[pkg]["structures"]}

    def test_every_structure_found(self):
        for pkg in ("synth_v1", "synth_clean"):
            got, want = self.recs(pkg), truth(pkg)
            self.assertEqual(set(got), set(want), pkg)
            self.assertEqual(len(self.res[pkg]["structures"]), len(want))

    def test_attributes_match_truth(self):
        for pkg in ("synth_v1", "synth_clean"):
            got, want = self.recs(pkg), truth(pkg)
            for key, t in want.items():
                r = got[key]
                self.assertEqual(r["n_spans"], t["nspans"], key)
                self.assertAlmostEqual(r["span_m"], t["span_m"], 3, key)
                self.assertAlmostEqual(r["span_total_m"], t["total_length_m"], 3, key)
                self.assertEqual(r["width_m"], t["width_m"], key)
                self.assertEqual(r["vertical_clearance_m"], t["vertical_clearance_m"], key)
                self.assertEqual(r["chainage_m"], t["chainage_m"], key)
                self.assertEqual(r["page"], t["page"], key)
                if r["skew_deg"] is not None:
                    self.assertEqual(r["skew_deg"], t["skew_deg"], key)
                if t["height_m"] is not None:
                    self.assertEqual(r["height_m"], t["height_m"], key)
                if t["type"] in ("MJB", "MNB"):
                    self.assertEqual(r["overall_length_m"], t["total_length_m"], key)
                    self.assertEqual(r["disposition"], "reconstruct")
                self.assertEqual(r["type_family"], sch_b.FAMILY[t["type"]])

    def test_planted_values_visible(self):
        v1, clean = self.recs("synth_v1"), self.recs("synth_clean")
        self.assertEqual(v1["LVUP@36240"]["span_arrangement"], "1x10.5")      # D17
        self.assertEqual(clean["LVUP@36240"]["span_arrangement"], "1x12")
        self.assertEqual(v1["VUP@27900"]["vertical_clearance_m"], 5.0)        # D16
        self.assertEqual(v1["BOX@22700"]["span_total_m"], 7.0)                # D14
        self.assertIn("BOX@18420", v1)                                        # D13 duplicate kept
        self.assertEqual(v1["PIPE@23900"]["span_arrangement"], "2x1.2")
        self.assertEqual(v1["VUP@16520"]["disposition"], "new")

    def test_facts_in_store(self):
        c = db.connect(":memory:")
        doc_id = db.insert_document(c, sha256="x", rel_path=PDF, role="SCHEDULE_B")
        doc = c.execute("SELECT * FROM document WHERE id=?", (doc_id,)).fetchone()
        st = sch_b.store(c, doc, self.res["synth_v1"])
        self.assertEqual(st["structures"], 27)
        rows = [f for f in db.facts_for(c, entity="structure") if f["key_struct"] == "MJB@14250"]
        attrs = {f["attribute"]: f["value"] for f in rows}
        self.assertEqual(attrs["span_arrangement"], "3x30")
        self.assertEqual(attrs["overall_length_m"], "90.0")
        self.assertEqual(attrs["type_family"], "bridge")
        self.assertEqual({f["extract_id"] for f in rows}.__len__(), 1)           # one row = one extract
        f = rows[0]
        self.assertEqual((f["source_role"], f["page"], f["key_chainage_m"]), ("SCHEDULE_B", 6, 14250))
        self.assertEqual(len(json.loads(f["bbox"])), 4)
        self.assertEqual(sch_b.extract(c, doc, "/nonexistent.pdf")["not_read"], 1)

    def test_probe(self):
        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = agg.main(["sch_b_structures", "--sample", str(FIX / "synth_v1"), "--out", f"{d}/s.xlsx",
                               "--expect", "structures==27", "--expect", "span_parse_fail_pct==0",
                               "--expect", "with_type_pct==100"])
            self.assertEqual(rc, 0, out.getvalue())
            self.assertTrue(Path(d, "s.xlsx").exists())


if __name__ == "__main__":
    unittest.main()
