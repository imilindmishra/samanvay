"""C06-SUM / C06-LINK / C06-LABEL: formula-pattern checks on a synthetic estimate workbook (samanvay.extract.formulas)."""
import tempfile, unittest
from pathlib import Path

import openpyxl

from samanvay import db
from samanvay.extract import formulas
from tests._rulefix import fixture_copy, keys, run


def workbook(path):
    wb = openpyxl.Workbook()
    ms = wb.active
    ms.title = "Mes"
    ms.append(["Sr", "Description", "Nos", "Qty"])
    ms.append([1, 2, 3, 4])                                       # column numbering under the header
    for r, q in zip(range(3, 9), (10, 20, 30, 40, 5, 6)):         # block 1: 6 lines ...
        ms[f"B{r}"], ms[f"C{r}"], ms[f"D{r}"] = f"line {r}", 1, q
    ms["C10"], ms["D10"] = "Total :", "=SUM(D3:D6)"               # ... PLANTED: total stops at D6, D7:D8 left out
    for r in range(12, 16):                                       # block 2: full SUM (control)
        ms[f"B{r}"], ms[f"D{r}"] = f"line {r}", r
    ms["C16"], ms["D16"] = "Total :", "=SUM(D12:D15)"
    for r in range(18, 21):                                       # block 3: sub-total, add-on, total of both (control)
        ms[f"B{r}"], ms[f"D{r}"] = f"line {r}", r
    ms["C21"], ms["D21"] = "Sub-total", "=SUM(D18:D20)"
    ms["B22"], ms["D22"] = "Add 5 %", "=D21*0.05"
    ms["C23"], ms["D23"] = "Total", "=SUM(D21:D22)"
    for r in (25, 26, 27, 29, 30):                                # block 4: two parts split by a heading row (control)
        ms[f"B{r}"], ms[f"D{r}"] = f"line {r}", r
    ms["B28"] = "Part B"
    ms["C31"], ms["D31"] = "Total Part B", "=SUM(D29:D30)"
    for r in range(33, 37):                                       # block 5: typed add-on row picked up by the
        ms[f"B{r}"], ms[f"D{r}"] = f"line {r}", r                 # grand total below the SUM (control)
    ms["B37"], ms["D37"] = "Add royalty", 7
    ms["C38"], ms["D38"] = "Total", "=SUM(D33:D36)"
    ms["C39"], ms["D39"] = "Grand Total", "=D38+D37"
    # controls: a typed row next to a SUM range that some other formula uses is not "left out"
    for top, extra in ((41, "Less recovery"), (57, "Add royalty"), (65, "Extra item")):
        for r in range(top, top + 4):
            ms[f"B{r}"], ms[f"D{r}"] = f"line {r}", r
        ms[f"B{top + 4}"], ms[f"D{top + 4}"] = extra, 3
        ms[f"C{top + 5}"], ms[f"D{top + 5}"] = "Total", f"=SUM(D{top}:D{top + 3})"
    ms["B47"], ms["D47"] = "Net amount", "=D46-D45"              # S1 net = total - recovery
    ms["C63"], ms["E63"] = "Grand Total", "=D62+D61"             # S5 grand total in the next column
    ms["H1"] = "=D69"                                            # S6 a cell elsewhere on the sheet quotes it
    ms["B49"], ms["D49"] = "Quantity per 10 units", 10           # S2 rate-analysis divisor above the range
    for r in range(50, 54):
        ms[f"B{r}"], ms[f"D{r}"] = f"line {r}", r
    ms["C54"], ms["D54"] = "Total", "=SUM(D50:D53)"
    ms["B55"], ms["D55"] = "Rate per unit", "=D54/D49"
    for name in ("MesA", "MesB"):
        s = wb.create_sheet(name)
        for r in range(1, 12):
            s[f"A{r}"], s[f"D{r}"], s[f"E{r}"] = r, r * 10, "cum"
    for name, odd in (("Abs", {4: ("C",)}),                     # PLANTED: unit of row 4 from the other sheet
                      ("Abs2", {5: ("A", "B", "C")})):           # control: whole row 5 from the other sheet
        s = wb.create_sheet(name)
        s.append(["Sr", "Qty", "Unit", "Description"])
        for r in range(2, 7):
            for col, src in (("A", "A"), ("B", "D"), ("C", "E")):
                sh = "MesB" if col in odd.get(r, ()) else "MesA"
                s[f"{col}{r}"] = f"=+'{sh}'!{src}{r + 3}"
            s[f"D{r}"] = f"item {r}"
    rc = wb.create_sheet("Recap")
    rc.append(["No", "Item", "Amount"])
    for row in (("1", "Sub estimate 1", 100), ("2", "Sub estimate 2", 200),
                (None, "Total Civil Cost", "=SUM(C2:C3)"),
                ("i", "Labour cess @ 1%", "=C4*1%"),
                ("(A)", "Civil cost with cess", "=C4+C5"),
                ("ii", "GST @ 18% on (A)", "=C6*18%"),                         # control: base matches
                ("(B)", "Total with GST (A+ii)", "=C6+C7"),                    # control: composition matches
                ("iii", "Contingency @ 1% on (A)", "=C4*1%"),                  # PLANTED: base is the total, not (A)
                ("iv", "Supervision @ 1% on (A)", "=C6*1%"),                   # control
                ("(C)", "Total Project Cost (B+iii+iv)", "=C8+C9"),            # PLANTED: iv not added
                ("(D)", "Total with centages (C+v)", "=C11"),                  # v maps to no row: skipped
                ("(E)", "Check total (iii+iv)", "=SUM(C9:C10)")):              # control: range form
        rc.append([row[0], row[1], row[2]])
    r2 = wb.create_sheet("Recap2")
    r2.append(["No", "Item", "Amount"])
    for row in (("(A)", "Civil works", 100), ("(B)", "Utility shifting", 50),
                (None, "Total (A+B)", "=C2+C3"),
                ("i", "GST @ 18% on (A+B)", "=C4*18%"),                        # control: base is the (A+B) sub-total
                ("iii", "Item iii", 10), ("iv", "Item iv", 20),
                ("(C)", "Sub-total (iii+iv)", "=C6+C7"),
                ("(D)", "Total (A+C)", "=C2+C6+C7"),                           # control: (C) written out as iii+iv
                ("(E)", "Total (A+C)", "=C2+C6"),                              # PLANTED: iv of (C) left out
                ("v", "Insurance @ 1% on (A+B)", "=C2*1%"),                    # PLANTED: base is (A) only
                ("(F)", "Sub-total (B+iii)", "=C3+C6"),
                ("(G)", "Total (B+F)", "=C12"),                                # control: B already inside (F)
                ("(H)", "Total (A+iii)", "=C4+C6")):                           # PLANTED: C4 also brings in (B)
        r2.append(list(row))
    r3 = wb.create_sheet("Recap3")                                # code headings without amounts
    for row in (("No", "Item", "Amount"), ("A", "Road works", None), (None, "Earthwork", 100),
                (None, "Pavement", 200), (None, "Total of A", "=SUM(C3:C4)"), ("B", "Structures", None),
                (None, "Culverts", 50), (None, "Bridges", 70), (None, "Total of B", "=SUM(C7:C8)"),
                (None, "Total (A+B)", "=C5+C9"),                               # control
                (None, "GST @ 18% on (A+B)", "=C10*18%"),                      # control
                (None, "Contingency @ 1% on (A)", "=C5*1%"),                   # control
                (None, "Supervision @ 1% on (A)", "=C9*1%")):                  # PLANTED: taken on B's total
        r3.append(list(row))
    r4 = wb.create_sheet("Recap4")                                # nested parts: B = C + D, D = iii + iv
    for row in (("No", "Item", "Amount"), ("(A)", "Civil", 100), ("(C)", "Part C", 30), ("iii", "Item iii", 5),
                ("iv", "Item iv", 6), ("(D)", "Part D (iii+iv)", "=C4+C5"), ("(B)", "Part B (C+D)", "=C3+C6"),
                (None, "Total (A+B)", "=C2+C6+C3"),                            # control: one level down
                (None, "Total (A+B)", "=C2+C3+C4+C5"),                         # control: two levels down
                (None, "Total (A+B)", "=C2+C3+C4")):                           # PLANTED: iv of D left out
        r4.append(list(row))
    wb.save(path)


def probes(path):
    """Layouts where the checks must abstain (or only give Minor)."""
    from openpyxl.workbook.defined_name import DefinedName
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    def sheet(title, rows):
        s = wb.create_sheet(title)
        for row in rows:
            s.append(list(row))
        return s
    sheet("L1", [("Sr", "Description", "Amount"), ("A", "Road works", 100), ("B", "Structures", 200),
                 ("C", "Miscellaneous", 50), (None, "Total Civil Cost (A)", "=SUM(C2:C4)"),   # A also a trailing code
                 (None, "GST @ 18% (B)", "=C5*18%"), (None, "Total (A+B)", "=C5+C6"),
                 (None, "Contingency @ 1% on (A)", "=C5*1%")])
    sheet("L2", [("Sr", "EPC", "Amount"), ("(A)", "Civil", 100), ("(B)", "GST", "=C2*18%"),
                 (None, "Total (A+B)", "=C2+C3"), (None, None, None),
                 (None, "HAM: Total (A+B)", "=C8+C9"), (None, None, None),                     # adds rows below it
                 ("(A)", "Civil", 120), ("(B)", "GST", "=C8*18%")])
    sheet("L5", [("Sr", "Description", "Amount"), ("A", "Road works", 100), ("B", "Structures", 200),
                 ("C", "Utility shifting (NIL)", 0), (None, "Total (A+B)", "=SUM(C2:C4)")])   # same money
    sheet("S1", [("Sr", "Description", "Qty"), (1, "WMM", None), (None, "Qty as per BOQ", 650),
                 (None, "Stretch 1", 250), (None, "Stretch 2", 400), (None, "Total", "=SUM(C4:C5)")])
    for name, use in (("S2", '=SUMIF(S2Rec!A:A,"Utility (separate)",S2Rec!B:B)'),
                      ("S5", "=Utility"), ("S6", '=VLOOKUP("Utility (separate)",S6Rec!A:B,2,0)')):
        sheet(name + "Rec", [("Item", "Amount"), ("Civil", 1000), ("Electrical", 500), ("Utility (separate)", 300),
                             ("Total", "=SUM(B2:B3)")])
        sheet(name + "Sum", [("Utility", use)])
    dn = DefinedName("Utility", attr_text="S5Rec!$B$4")
    try:
        wb.defined_names["Utility"] = dn
    except TypeError:
        wb.defined_names.append(dn)
    sheet("Dyn", [("Item", "Amount", "Pick"), ("a", 10, "=INDEX(A2:A4,2)"), ("b", 20), ("c", 30),
                  ("Total", "=SUM(B2:B3)")])                                     # PLANTED, but INDEX on the sheet
    wb.save(path)


class FormulaChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.path = str(Path(cls.tmp.name) / "estimate.xlsx")
        workbook(cls.path)
        cls.c = db.connect(":memory:")
        cls.run_id = db.insert_run(cls.c, project_id="t", started="t")
        did = db.insert_document(cls.c, run_id=cls.run_id, sha256="-", rel_path="estimate.xlsx", role="COST_ESTIMATE")
        cls.st = formulas.extract(cls.c, cls.c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def facts(self, attr):
        return {f["key_struct"]: f for f in db.facts_for(self.c, "xl_formula", attr)}

    def test_short_sum_caught_full_and_subtotal_sums_not(self):
        self.assertEqual(set(self.facts("sum_short")), {"Mes!D10"})
        om = self.facts("sum_short_omitted")["Mes!D10"]
        self.assertEqual((om["text"], float(om["value"])), ("D7:D8", 11.0))
        self.assertGreaterEqual(self.st["sums_checked"], 5)

    def test_outlier_link_caught_consistent_rows_not(self):
        self.assertEqual(set(self.facts("link_outlier")), {"Abs!C4"})
        self.assertEqual(self.facts("link_outlier")["Abs!C4"]["value"], "MesB")
        self.assertEqual(self.facts("link_outlier_sibling")["Abs!C4"]["value"], "MesA")

    def test_label_mismatch_caught_matching_labels_not(self):
        self.assertEqual(set(self.facts("label_mismatch")), {"Recap!C9", "Recap!C11", "Recap2!C10", "Recap2!C11",
                                                                "Recap2!C14", "Recap3!C13", "Recap4!C10"})
        self.assertIn("iv=C10", self.facts("label_mismatch_detail")["Recap!C11"]["value"])

    def test_rules(self):
        out = run(self.c, self.run_id, "C06-SUM", "C06-LINK", "C06-LABEL")
        self.assertEqual(keys(out), ["arithmetic:Abs!C4", "arithmetic:Mes!D10", "arithmetic:Recap!C11",
                                     "arithmetic:Recap!C9", "arithmetic:Recap2!C10", "arithmetic:Recap2!C11",
                                     "arithmetic:Recap2!C14", "arithmetic:Recap3!C13", "arithmetic:Recap4!C10"])
        sev = {r["fingerprint"].split("|")[1]: (r["rule_id"], r["severity"]) for r in out["FINDING"]}
        self.assertEqual(sev, {"arithmetic:Abs!C4": ("C06-LINK", "Advisory"), "arithmetic:Mes!D10": ("C06-SUM", "Major"),
                               "arithmetic:Recap!C11": ("C06-LABEL", "Major"), "arithmetic:Recap!C9": ("C06-LABEL", "Minor"),
                               "arithmetic:Recap2!C10": ("C06-LABEL", "Major"), "arithmetic:Recap2!C11": ("C06-LABEL", "Minor"),
                               "arithmetic:Recap2!C14": ("C06-LABEL", "Major"), "arithmetic:Recap3!C13": ("C06-LABEL", "Minor"),
                               "arithmetic:Recap4!C10": ("C06-LABEL", "Major")})
        self.assertEqual(len(out["PASS"]), 3)
        msg = [r["message"] for r in out["FINDING"] if r["rule_id"] == "C06-SUM"][0]
        self.assertIn("D7:D8", msg)


    def test_two_workbooks_with_the_same_sheet_names_kept_apart(self):
        c = db.connect(":memory:")
        rid = db.insert_run(c, project_id="t", started="t")
        for n in (1, 2):
            did = db.insert_document(c, run_id=rid, sha256=str(n), rel_path=f"estimate{n}.xlsx", role="COST_ESTIMATE")
            formulas.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), self.path)
        out = run(c, rid, "C06-SUM", "C06-LINK")
        self.assertEqual(keys(out), ["arithmetic:Abs!C4"] * 2 + ["arithmetic:Mes!D10"] * 2)
        self.assertEqual(len({r["id"] for r in out["FINDING"]}), 4)


class Abstain(unittest.TestCase):
    def test_probes_give_no_finding_or_minor(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "probes.xlsx")
            probes(path)
            c = db.connect(":memory:")
            rid = db.insert_run(c, project_id="t", started="t")
            did = db.insert_document(c, run_id=rid, sha256="-", rel_path="probes.xlsx", role="COST_ESTIMATE")
            formulas.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), path)
        out = run(c, rid, "C06-SUM", "C06-LINK", "C06-LABEL")
        got = [(r["fingerprint"].split("|")[1], r["severity"]) for r in out["FINDING"]]
        self.assertEqual(got, [("arithmetic:Dyn!B5", "Minor")])
        self.assertIn("no direct reference to them was found", out["FINDING"][0]["message"])


class Fixtures(unittest.TestCase):
    def test_clean_package_no_findings(self):
        c, r = fixture_copy("synth_clean")
        out = run(c, r, "C06-SUM", "C06-LINK", "C06-LABEL")
        self.assertEqual(keys(out), [])
        self.assertEqual(len(out["PASS"]), 3)

    def test_v1_short_bill_subtotal_left_to_c06(self):
        c, r = fixture_copy("synth_v1")
        self.assertEqual(keys(run(c, r, "C06-SUM", "C06-LINK", "C06-LABEL")), [])


if __name__ == "__main__":
    unittest.main()
