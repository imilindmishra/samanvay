"""Estimate structure sheets -> C04: skew, strict overall width, type family (overall length is not read).
Invented workbook layout built with openpyxl (formula cells get cached values patched into the sheet XML)."""
import re, tempfile, unittest, zipfile
from pathlib import Path

import openpyxl

from samanvay import db
from samanvay.extract import estimate as E
from samanvay.rules import engine


def workbook(path):
    wb, cache = openpyxl.Workbook(), {}

    def fx(ws, ref, formula, value):            # formula + the value Excel would have cached
        ws[ref] = formula
        cache.setdefault(wb.worksheets.index(ws) + 1, {})[ref] = value

    br = wb.active
    br.title = "Bridge Works"
    hdr = ["Item", "Chainage (km)", "Type of Structure", "Span Arrangement (m)", "Skew Angle (deg)",
           "Overall Width (m)", None, "Deck Area (sqm)", "Amount (Rs)"]
    br.append(["Part 1"]); br.append(hdr)
    # km, type, spans, skew, width, helper G, area formula (None = typed constant)
    rows = [(10.0, "Minor Bridge", "2 x 15", 0, 12.0, 30, "=F{r}*G{r}"),        # length 30
            (20.0, "Minor Bridge", "1 x 15", 30, 12.5, 15, "=G{r}*F{r}"),       # planted skew + width
            (30.0, "Minor Bridge", "1 x 12", None, 12.0, 12, None),            # blank skew, constant area
            (35.0, "Minor Bridge", "1 x 12", "-", 12.0, 12, None),             # '-' = no skew
            (45.0, "Minor Bridge", "2 x 10", 25, 12.0, 20, "=F{r}*G{r}/COS(RADIANS(E{r}))"),  # skewed: abstain
            (47.0, "Minor Bridge", "1 x 10", 0, 12.0, 10, "=F{r}*G{r}*2"),     # constant multiplier: abstain
            (48.0, "Minor Bridge", "1 x 10", 0, 12.0, 25, "=F{r}*G{r}")]       # factor != spans (25 vs 10): abstain
    for i, (km, typ, spans, sk, w, g, f) in enumerate(rows):
        r = br.max_row + 1
        br.append([i + 1, km, typ, spans, sk, w, g, None if f else w * g, 1e6])
        if f:
            fx(br, f"H{r}", f.format(r=r), w * g * (2 if "*2" in f else 1.103 if "COS" in f else 1))
    br.append([]); br.append(["Part 2"]); br.append(hdr)
    r = br.max_row + 1
    br.append([1, 40.0, "Major Bridge", "3 x 20", 0, 16.0, 60, None, 5e7])
    fx(br, f"H{r}", f"=F{r}*G{r}", 960.0)           # length 60 vs Sch B 61.5: planted

    up = wb.create_sheet("Underpass Works")         # no width column: never infer one
    up.append(["Sl", "Chainage", "Structure", "Vent Size", "Nos", "Length (m)", "Rate per m", None, None, "Opening"])
    for i, (ch, typ, size) in enumerate([(50000, "PUP", "1x7"), (60000, "VUP", "1x20")]):
        r = i + 2
        span = float(size.split("x")[1])
        up.append([i + 1, ch, typ, size, 1, 24.0, 45000, None, None, span])
        fx(up, f"H{r}", f"=F{r}*G{r}", 24.0 * 45000)  # length x rate per metre
        fx(up, f"I{r}", f"=E{r}*J{r}", span)          # single-span helper: nos x opening

    cv = wb.create_sheet("CD Works")
    cv.append(["Sr. No.", "Existing Chainage", "Design Chainage", "Proposed Type of structure", "Vent (No. x Span)",
               "Length (m)", "Amount (Rs.)"])
    for i, ch in enumerate((70000, 80000, 90000)):
        cv.append([i + 1, None, ch, "Box Culvert", "1 x 2", 20.0, 1e6])   # length = barrel across the road
    pb = wb.create_sheet("Probe Headers")    # skew / length header probes: only the bridge length column counts
    pb.append(["Chainage", "Type of Structure", "Span Arrangement", "Skew Span (m)", "Length along skew (m)",
               "Length of approach slab (m)", "Length of bridge (m)", "Overall Length (skew) m"])
    pb.append([100000, "Minor Bridge", "1 x 20", 23.1, 23.1, 3.5, 20.0, 23.1])

    pv = wb.create_sheet("Probe Values")     # skew cell values; two generic length columns -> no length
    pv.append(["Chainage", "Type of Structure", "Angle of Skew (°)", "Length (m)", "Length of structure (m)"])
    for ch, sk in ((101000, "Right 1:4"), (102000, "10 & 20"), (103000, 95), (104000, "12°")):
        pv.append([ch, "Minor Bridge", sk, 30.0, 30.0])

    da = wb.create_sheet("Probe Areas")      # area = width x length only with spans and a non-skew length header
    da.append(["Chainage", "Type of Structure", "Span Arrangement", "Deck Width (m)", "Deck Length (m)",
               "Length along skew (m)", "Deck Area (sqm)"])
    for i, (ch, spans, col) in enumerate(((110000, "1 x 20", "F"), (115000, None, "E"), (118000, "1 x 20", "E"))):
        r = i + 2
        da.append([ch, "Minor Bridge", spans, 12.0, 20.0, 20.0])
        fx(da, f"G{r}", f"=D{r}*{col}{r}", 240.0)

    mx = wb.create_sheet("Probe Mixed")      # culverts and bridges in one table: a plain length column is a barrel
    mx.append(["Design Chainage", "Proposed Type of structure", "Vent (No. x Span)", "Length (m)"])
    mx.append([120000, "Box Culvert", "1 x 3", 24.0])
    mx.append([125000, "Minor Bridge", "1 x 12", 30.0])
    pw = wb.create_sheet("Probe Widths")     # overall width beside a carriageway width: only the overall one
    pw.append(["Chainage", "Type of Structure", "Overall Width (m)", "Carriageway Width (m)", "Length of Pile (m)"])
    pw.append([130000, "Minor Bridge", 12.0, 7.5, 18.0])
    pw2 = wb.create_sheet("Probe Widths 2")  # two overall-width candidates: abstain
    pw2.append(["Chainage", "Type of Structure", "Overall Width (m)", "Deck Width (m)"])
    pw2.append([131000, "Minor Bridge", 12.0, 11.0])
    wb.save(path)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    for idx, cells in cache.items():
        name = f"xl/worksheets/sheet{idx}.xml"
        xml = files[name].decode()
        for ref, v in cells.items():
            xml = re.sub(rf'(<c r="{ref}"[^>]*><f>[^<]*</f>)<v\s*/>', rf"\g<1><v>{v!r}</v>", xml)
        files[name] = xml.encode()
    with zipfile.ZipFile(path, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)


SCH_B = [  # type, family, chainage, attrs
    ("MNB", "bridge", 10000, {"skew_deg": 0.0, "width_m": 12.0, "overall_length_m": 30.0, "span_arrangement": "2x15"}),
    ("MNB", "bridge", 20000, {"skew_deg": 0.0, "width_m": 12.0, "overall_length_m": 15.0}),
    ("MNB", "bridge", 30000, {"skew_deg": 0.0, "width_m": 12.0, "overall_length_m": 12.0}),
    ("MNB", "bridge", 35000, {"skew_deg": 0.0}),
    ("MNB", "bridge", 45000, {"skew_deg": 25.0, "overall_length_m": 20.0}),   # square length of a skewed bridge
    ("MNB", "bridge", 47000, {"overall_length_m": 10.0}),
    ("MNB", "bridge", 48000, {"overall_length_m": 10.0}),
    ("MJB", "bridge", 40000, {"skew_deg": 0.0, "overall_length_m": 61.5, "width_m": 16.0}),
    ("PUP", "underpass", 50000, {"width_m": 24.0, "overall_length_m": 7.0}),
    ("VUP", "underpass", 60000, {"width_m": 30.0}),
    ("SYPHON", "bridge", 70000, {}),
    ("BOX", "culvert", 80000, {"overall_length_m": 2.0}),                   # vent length
    ("CULVERT", "culvert", 90000, {}),
    ("MNB", "bridge", 100000, {"skew_deg": 0.0, "overall_length_m": 20.0}),
    ("MNB", "bridge", 101000, {"skew_deg": 0.0, "overall_length_m": 12.0}),
    ("MNB", "bridge", 102000, {"skew_deg": 0.0}),
    ("MNB", "bridge", 103000, {"skew_deg": 0.0}),
    ("MNB", "bridge", 104000, {"skew_deg": 12.0}),
    ("MNB", "bridge", 110000, {"overall_length_m": 25.0}),
    ("MNB", "bridge", 115000, {"overall_length_m": 25.0}),
    ("MNB", "bridge", 118000, {"overall_length_m": 20.0}),
    ("BOX", "culvert", 120000, {"overall_length_m": 3.0}),
    ("MNB", "bridge", 125000, {"overall_length_m": 12.0}),
    ("MNB", "bridge", 130000, {"width_m": 12.0, "overall_length_m": 30.0}),
    ("MNB", "bridge", 131000, {"width_m": 16.0}),
]


class LoopEstimate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = Path(cls.tmp.name) / "est.xlsx"
        workbook(path)
        c = cls.c = db.connect(":memory:")
        cls.run_id = db.insert_run(c, project_id="t", started="t")
        sb = db.insert_document(c, run_id=cls.run_id, sha256="a", rel_path="b.pdf", role="SCHEDULE_B")
        for typ, fam, ch, attrs in SCH_B:
            ex = db.insert_extract(c, doc_id=sb)
            for a, v in {"type": typ, "type_family": fam, "chainage_m": ch, **attrs}.items():
                db.insert_fact(c, extract_id=ex, entity="structure", key_chainage_m=ch, key_struct=f"{typ}@{ch}",
                               attribute=a, value=v, source_role="SCHEDULE_B")
        did = db.insert_document(c, run_id=cls.run_id, sha256="b", rel_path="e.xlsx", role="COST_ESTIMATE")
        cls.st = E.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), str(path))
        engine.run_rules(c, cls.run_id, only=["C04"])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def est(self, attr):
        return {f["key_struct"]: float(f["value"]) for f in db.facts_for(self.c, "structure", attr, "COST_ESTIMATE")}

    def outcomes(self, status):
        return {r["fingerprint"].split("|")[1]: r for r in self.c.execute(
            "SELECT * FROM finding WHERE run_id=? AND rule_id='C04' AND status=?", (self.run_id, status))}

    def test_extracted(self):
        self.assertEqual(self.st["structures"], 25)          # both tables of the first sheet + the other sheets
        sk = self.est("skew_deg")
        self.assertEqual({k: sk[k] for k in ("MNB@10000", "MNB@20000", "MNB@35000", "MNB@45000")},
                         {"MNB@10000": 0, "MNB@20000": 30, "MNB@35000": 0, "MNB@45000": 25})
        self.assertNotIn("MNB@30000", sk)
        self.assertEqual({k: v for k, v in sk.items() if int(k.split("@")[1]) >= 100000}, {"MNB@104000": 12})
        # overall length is never read from the estimate (goal 1c BLOCKED: no strict header reading)
        self.assertEqual(self.est("overall_length_m"), {})
        w = self.est("width_m")
        self.assertEqual(w["MNB@130000"], 12.0)                 # overall width, not the carriageway width
        self.assertNotIn("MNB@131000", w)                      # two overall-width columns: abstain
        self.assertFalse({"PUP@50000", "VUP@60000"} & set(w))   # helpers (nos x opening, length x rate) ignored

    def test_planted_found(self):
        f = self.outcomes("FINDING")
        self.assertEqual(sorted(f), ["skew:MNB@20000", "structure_type:SYPHON@70000",
                                     "structure_width:MNB@20000"])
        self.assertEqual(f["skew:MNB@20000"]["severity"], "Minor")
        self.assertIn("no skew", f["skew:MNB@20000"]["required_value"])

    def test_controls_pass(self):
        p = self.outcomes("PASS")
        for key in ("skew:MNB@10000", "skew:MNB@35000", "skew:MNB@45000", "structure_type:BOX@80000",
                    "structure_type:CULVERT@90000", "skew:MNB@104000", "structure_width:MNB@130000"):
            self.assertIn(key, p, key)
        every = set(p) | set(self.outcomes("FINDING"))
        for key in ("skew:MNB@30000", "structure_length:MNB@30000", "structure_length:MNB@45000",
                    "structure_length:MNB@47000", "structure_length:MNB@48000", "structure_length:BOX@80000",
                    "structure_length:PUP@50000", "structure_width:PUP@50000", "structure_width:VUP@60000",
                    "skew:MNB@100000", "skew:MNB@101000", "skew:MNB@102000", "skew:MNB@103000",
                    "structure_length:MNB@101000", "structure_length:MNB@110000", "structure_length:MNB@115000",
                    "structure_length:BOX@120000", "structure_length:MNB@125000", "structure_length:MNB@10000",
                    "structure_length:MNB@20000", "structure_length:MJB@40000", "structure_length:MNB@100000",
                    "structure_length:MNB@118000", "structure_length:MNB@130000", "structure_width:MNB@131000"):
            self.assertNotIn(key, every, key)


if __name__ == "__main__":
    unittest.main()
