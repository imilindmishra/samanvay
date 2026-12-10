"""Loop 2: C06 typed constant vs the source its sibling links imply; C06-LABEL nearest-definition scoping;
C24-NEAR near-duplicate BOQ items. Synthetic data only."""
import tempfile, unittest
from pathlib import Path

import openpyxl

from samanvay import db
from samanvay.extract import estimate, formulas
from tests._rulefix import Pkg, keys, run


def override_workbook(path):
    """Mes: item k has a line row and a 'Total' row (row 3k+2, value 10k). Abs/Abs2 quantity k links that total;
    items 5 and 6 are typed. Abs links plainly (source resolvable); Abs2 scales the link (=1*..., not resolvable)."""
    wb = openpyxl.Workbook()
    ms = wb.active
    ms.title = "Mes"
    ms.append(["Sr", "Description", "Label", "Qty"])
    for k in range(1, 11):
        ms[f"A{3 * k}"], ms[f"B{3 * k}"] = k, f"item {k}"
        ms[f"C{3 * k + 1}"], ms[f"D{3 * k + 1}"] = "line", 10 * k
        ms[f"C{3 * k + 2}"], ms[f"D{3 * k + 2}"] = "Total", 10 * k
    for name, link in (("Abs", "='Mes'!D{}"), ("Abs2", "=1*'Mes'!D{}")):
        s = wb.create_sheet(name)
        s.append(["Sr. No.", "Quantity", "Unit", "Description", "Rate", "Amount"])
        for k in range(1, 11):
            r = k + 1
            s[f"A{r}"], s[f"C{r}"], s[f"D{r}"], s[f"E{r}"], s[f"F{r}"] = k, "cum", f"work item {k}", 100 + k, f"=B{r}*E{r}"
            s[f"B{r}"] = {5: 50, 6: 66}.get(k, link.format(3 * k + 2))  # 5: typed = its total (50); 6: typed 66 != 60
    wb.save(path)


class OverrideSource(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = str(Path(cls.tmp.name) / "est.xlsx")
        override_workbook(path)
        cls.c = db.connect(":memory:")
        cls.run_id = db.insert_run(cls.c, project_id="t", started="t")
        did = db.insert_document(cls.c, run_id=cls.run_id, sha256="-", rel_path="est.xlsx", role="COST_ESTIMATE")
        estimate.extract(cls.c, cls.c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), path)
        cls.out = run(cls.c, cls.run_id, "C06")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sources_resolved_only_for_plain_links(self):
        src = {f["key_struct"]: (f["text"], float(f["value"])) for f in db.facts_for(self.c, "xl_cell", "override_source")}
        self.assertEqual(src, {"Abs!B6": ("Mes!D17", 50.0), "Abs!B7": ("Mes!D20", 60.0)})
        flagged = {f["key_struct"] for f in db.facts_for(self.c, "xl_cell", "override")}
        self.assertEqual(flagged, {"Abs!B6", "Abs!B7", "Abs2!B6", "Abs2!B7"})

    def test_equal_passes_different_flagged_unresolvable_unchanged(self):
        self.assertEqual(keys(self.out), ["arithmetic:Abs!B7", "arithmetic:Abs2!B6", "arithmetic:Abs2!B7"])
        self.assertIn("arithmetic:Abs!B6", keys(self.out, "PASS"))
        f = {r["fingerprint"].split("|")[1]: r for r in self.out["FINDING"]}
        self.assertIn("Mes!D20, holds 60", f["arithmetic:Abs!B7"]["message"])
        self.assertTrue(f["arithmetic:Abs!B7"]["required_value"].startswith("60 (Mes!D20)"))
        self.assertNotIn("source", f["arithmetic:Abs2!B6"]["message"])       # old wording, old severity
        self.assertEqual({r["severity"] for r in self.out["FINDING"]}, {"Minor"})

    def test_anchor_and_copy_down_plans(self):
        # quantity links the item's total two rows below the item heading that the description links
        rf = [("Qty", "Desc")] + [(f"='Mes'!D{10 * k + 2}", f"='Mes'!B{10 * k}") for k in range(1, 4)]
        rf[2] = (7, "='Mes'!B20")
        self.assertEqual(estimate.implied_source("Abs", rf, 2, 0), ("cell", "Mes", "D", 22))
        rf = [("Qty",)] + [(f"='Mes'!D{r + 5}",) for r in range(2, 6)]                 # copied down: row r -> D(r+5)
        rf[3] = (7,)
        self.assertEqual(estimate.implied_source("Abs", rf, 3, 0), ("cell", "Mes", "D", 9))   # sheet row 4
        rf[2] = ("=2*'Mes'!D7",)                                                         # neighbour not a plain link
        self.assertIsNone(estimate.implied_source("Abs", rf, 3, 0))


def label_rows(rows):
    """(rf, rv) for label_mismatches from (code, label, amount or (formula, cached)) rows."""
    rf, rv = [], []
    for code, lab, a in rows:
        f, v = (a if isinstance(a, tuple) else (a, a))
        rf.append((code, lab, f)); rv.append((code, lab, v))
    return rf, rv


class LabelScoping(unittest.TestCase):
    def test_superseded_block_above_no_longer_silences(self):
        rf, rv = label_rows([("No", "Item", "Amount"),
                             ("(A)", "Civil (old)", 100), ("i", "GST old", ("=C2*18%", 18)),
                             ("(B)", "Total old (A+i)", ("=C2+C3", 118)),                    # control: old block
                             (None, None, None),
                             ("(A)", "Civil", 200), ("i", "GST @ 18% on (A)", ("=C6*18%", 36)),
                             ("ii", "Cess @ 1% on (A)", ("=C6*1%", 2)),
                             ("(B)", "Total (A+i+ii)", ("=C6+C7", 236)),                      # PLANTED: ii left out
                             ("(C)", "Total (A+i+ii)", ("=C6+C7+C8", 238))])                   # control
        found, _ = formulas.label_mismatches("R", rf, rv)
        self.assertEqual([(r + 1, lab) for r, _j, _f, _jl, lab, _d in found], [(9, "Total (A+i+ii)")])
        self.assertIn("ii=C8", found[0][5])

    def test_unrelated_code_reused_in_each_block_does_not_silence(self):
        rf, rv = label_rows([("No", "Item", "Amount"),
                             ("(A)", "Civil", 100), ("i", "GST @18% on (A)", ("=C2*18%", 18)),
                             ("(B)", "Electrical", 50), ("i", "GST @18% on (B)", ("=C4*18%", 9)),
                             (None, "Total (A+B)", ("=C2", 100))])                            # PLANTED: B left out
        found, _ = formulas.label_mismatches("R", rf, rv)
        self.assertEqual([r + 1 for r, *_ in found], [6])

    def test_named_code_defined_twice_in_one_block_abstains(self):
        rows = [("No", "Item", "Amount"),
                ("(A)", "Civil", 100), ("(A)", "Civil revised", 120),                       # A twice, adjacent
                ("i", "GST @ 18% on (A)", ("=C2*18%", 18)),                                  # takes the other A: unclear
                ("(B)", "Utility", 50), ("(C)", "Other", 10), ("(B)", "Utility revised", 60),
                (None, "Total (A+B)", ("=C3", 120))]                                         # B twice inside: unclear
        found, _ = formulas.label_mismatches("R", *label_rows(rows))
        self.assertEqual(found, [])
        rows[4] = (None, None, None)                                                         # B once: reported
        found, _ = formulas.label_mismatches("R", *label_rows(rows))
        self.assertEqual([r + 1 for r, *_ in found], [8])


ITEMS = [  # (sheet, row, description, unit, qty)
    ("Abs-A", 5, "Construction of granular sub-base by providing close graded material, mixing in a mechanical "
                 "mix plant at OMC", "cum", 100),
    ("Abs-A", 6, "Construction of granular subbase by providing close graded material, mixing in a mechanical "
                 "mix plant at OMC", "Cu.m", 120),                                         # PLANTED near-duplicate
    ("Abs-A", 7, "Providing and laying plain cement concrete M15 grade in open foundation", "cum", 10),
    ("Abs-A", 8, "Providing and laying plain cement concrete M20 grade in open foundation", "cum", 10),   # grade
    ("Abs-A", 9, "Providing and laying RCC pipe 600 mm dia for cross drainage works", "m", 10),
    ("Abs-A", 10, "Providing and laying RCC pipe 900 mm dia for cross drainage works", "m", 10),         # size
    ("Abs-A", 11, "Painting two coats on new concrete surfaces of kerb", "sqm", 10),
    ("Abs-A", 12, "Painting two coats on new concrete surfaces of kerb", "cum", 12),                    # unit
    ("Abs-A", 13, "Excavation in soil with disposal up to 3 m depth for foundations", "cum", 10),
    ("Abs-A", 14, "Excavation in soil with disposal 3 m to 6 m depth for foundations", "cum", 10),     # range
    ("Abs-A", 15, "Construction of lined drain on left side of the carriageway", "m", 10),
    ("Abs-A", 16, "Construction of lined drain on right side of the carriageway", "m", 10),             # side
    ("Abs-A", 17, "Excavation in ordinary rock using hydraulic excavator and tippers", "cum", 10),
    ("Abs-A", 18, "Excavation in hard rock using hydraulic excavator and tippers", "cum", 10),          # class
    ("Abs-A", 19, "Providing and erecting overhead sign board with retro reflective sheeting", "sqm", 10),
    ("Abs-A", 20, "(i) Providing and erecting overhead sign board with retro reflective sheeting", "sqm", 5),  # sub
    ("Abs-A", 21, "Providing and erecting overhead sign board with retro reflective sheeting on cantilever "
                  "gantry", "sqm", 5),                                                      # continuation (extra)
    ("Abs-A", 22, "Supplying and fixing kilometre stones of standard design", "no", 4),
    ("Abs-A", 23, "Supplying and fixing kilometre stones of standard design", "no", 4),     # exact: C24-BOQ only
    ("Abs-B", 5, "Providing tack coat with bitumen emulsion using pressure distributor", "sqm", 50),
    ("Abs-B.", 5, "Providing tack coat with bitumen emulsion using pressure distributer", "sqm", 50),  # copied bill
    ("Abs-C", 5, "Providing tack coat with bitumen emulsion using pressure distributor", "sqm", 70),  # other bill
]


class NearDuplicates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p = Pkg()
        for sheet, row, desc, unit, qty in ITEMS:
            kw = dict(sheet=sheet, struct=f"{sheet}!R{row}")
            p.fact("COST_ESTIMATE", "boq_item", "description", desc, cell=f"D{row}", **kw)
            p.fact("COST_ESTIMATE", "boq_item", "unit", unit, cell=f"C{row}", **kw)
            p.fact("COST_ESTIMATE", "boq_item", "qty", qty, cell=f"B{row}", **kw)
            p.fact("COST_ESTIMATE", "boq_item", "rate", 100, cell=f"E{row}", **kw)
            p.fact("COST_ESTIMATE", "boq_item", "amount", qty * 100, cell=f"F{row}", **kw)
        cls.c, cls.out = p.c, run(p.c, p.run, "C24-NEAR", "C24-BOQ")

    def by_rule(self, rule):
        return {r["fingerprint"].split("|")[1]: r for r in self.out["FINDING"] if r["rule_id"] == rule}

    def test_near_duplicate_caught_variants_not(self):
        got = self.by_rule("C24-NEAR")
        self.assertEqual(sorted(got), ["boq_duplicate:Abs-A!R6", "boq_duplicate:bill@Abs-B.!R5"])
        self.assertEqual(got["boq_duplicate:Abs-A!R6"]["severity"], "Minor")
        self.assertEqual(got["boq_duplicate:bill@Abs-B.!R5"]["severity"], "Advisory")
        fid = next(r["id"] for r in self.out["FINDING"] if r["fingerprint"] == "C24-NEAR|boq_duplicate:Abs-A!R6|-")
        ev = self.c.execute("SELECT e.cell FROM evidence v JOIN fact f ON f.id=v.fact_id JOIN extract e ON "
                            "e.id=f.extract_id WHERE v.finding_id=?", (fid,)).fetchall()
        self.assertEqual(sorted(r[0] for r in ev), ["D5", "D6"])

    def test_cut_descriptions_compared_on_their_whole_text(self):
        p = Pkg()
        head = "Providing and laying reinforced cement concrete in superstructure complete as per drawing " * 4
        for row, tail in ((5, " for 9 m span"), (6, " for 12 m span")):                # differ only after 300 chars
            full = head + tail
            kw = dict(sheet="Abs-D", struct=f"Abs-D!R{row}")
            p.fact("COST_ESTIMATE", "boq_item", "description", full[:300], cell=f"D{row}", text=full, **kw)
            p.fact("COST_ESTIMATE", "boq_item", "qty", 10 * row, cell=f"B{row}", **kw)
        self.assertEqual(keys(run(p.c, p.run, "C24-NEAR")), [])

    def test_negation_and_same_description(self):
        p = Pkg()
        rows = ((5, "Providing cement stabilised soil sub base course as per specification", 40),
                (6, "Providing cement unstabilised soil sub base course as per specification", 50),   # negation: kept apart
                (8, "Excavation for structures in ordinary soil including dewatering complete", 30),
                (9, "Excavation for structures in ordinary soil including dewatering complete", 70))  # sub-heads
        for row, desc, qty in rows:
            kw = dict(sheet="Abs-E", struct=f"Abs-E!R{row}")
            p.fact("COST_ESTIMATE", "boq_item", "description", desc, cell=f"D{row}", **kw)
            p.fact("COST_ESTIMATE", "boq_item", "unit", "cum", cell=f"C{row}", **kw)
            p.fact("COST_ESTIMATE", "boq_item", "qty", qty, cell=f"B{row}", **kw)
        out = run(p.c, p.run, "C24-NEAR")
        got = {r["fingerprint"].split("|")[1]: r for r in out["FINDING"]}
        self.assertEqual(sorted(got), ["boq_duplicate:Abs-E!R9"])
        self.assertEqual(got["boq_duplicate:Abs-E!R9"]["severity"], "Advisory")
        self.assertIn("the same description", got["boq_duplicate:Abs-E!R9"]["message"])

    def test_exact_duplicate_left_to_c24_boq(self):
        boq = self.by_rule("C24-BOQ")
        self.assertIn("boq_duplicate:Abs-A!R23", boq)
        self.assertNotIn("boq_duplicate:Abs-A!R23", self.by_rule("C24-NEAR"))


if __name__ == "__main__":
    unittest.main()
