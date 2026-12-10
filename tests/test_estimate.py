import json, unittest
from collections import defaultdict
from pathlib import Path

from samanvay import db
from samanvay.extract import estimate as E

FIX = Path(__file__).resolve().parent / "fixtures"


def run(pkg):
    c = db.connect()
    did = db.insert_document(c, sha256="-", rel_path="11_cost_estimate.xlsx", role="COST_ESTIMATE")
    st = E.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), str(FIX / pkg / "11_cost_estimate.xlsx"))
    return c, st


def by_cell(c, entity, attribute):
    return {(f["sheet"], f["cell"]): f for f in db.facts_for(c, entity, attribute)}


class EstimateV1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c, cls.st = run("synth_v1")
        cls.truth = json.loads((FIX / "synth_v1" / "truth.json").read_text())["docs"]["11_cost_estimate.xlsx"]

    def test_workbook_counts(self):
        self.assertEqual(self.st["sheets"], len(self.truth["sheets"]))
        self.assertEqual(self.st["hidden"], len(self.truth["hidden_sheets"]))
        self.assertEqual(self.st["formulas"], len(self.truth["formula_cells"]))
        self.assertEqual(self.st["not_read"], 0)

    def test_cached_errors(self):
        got = {(f["sheet"], f["cell"], f["value"]) for f in db.facts_for(self.c, "xl_cell", "cached_error")}
        self.assertEqual(got, {(e["sheet"], e["cell"], e["value"]) for e in self.truth["errors"]})
        self.assertTrue(all(f["source_role"] == "COST_ESTIMATE" for f in db.facts_for(self.c, "xl_cell")))

    def test_override(self):
        got = {(f["sheet"], f["cell"]) for f in db.facts_for(self.c, "xl_cell", "override")}
        self.assertEqual(got, {(o["sheet"], o["cell"]) for o in self.truth["overrides"]})
        sib = db.facts_for(self.c, "xl_cell", "override_sibling")[0]
        self.assertTrue(sib["text"].startswith("="))
        flagged = [f["key_struct"] for f in db.facts_for(self.c, "boq_item", "override")]
        self.assertEqual(flagged, ["Abs-MCW!R11"])

    def test_items_and_totals(self):
        amt, qty, rate = (by_cell(self.c, "boq_item", a) for a in ("amount", "qty", "rate"))
        tot = by_cell(self.c, "boq_total", "amount")
        for sheet, ab in self.truth["abstracts"].items():
            for it in ab["items"]:
                f = amt[(sheet, it["amount_cell"])]
                self.assertAlmostEqual(float(f["value"]), it["amount"], places=2)
                self.assertAlmostEqual(float(qty[(sheet, f"B{it['row']}")]["value"]), it["qty"], places=3)
                self.assertAlmostEqual(float(rate[(sheet, f"E{it['row']}")]["value"]), it["rate"], places=3)
            self.assertAlmostEqual(float(tot[(sheet, ab["total_cell"])]["value"]), ab["total"], places=2)
        items = defaultdict(dict)
        for f in db.facts_for(self.c, "boq_item"):
            items[f["key_struct"]][f["attribute"]] = f["value"]
        dup = [items[f"Abs-MCW!R{r}"] for r in self.truth["duplicates"][0]["rows"]]
        self.assertEqual(dup[0]["description"], dup[1]["description"])
        self.assertEqual(dup[0]["unit"], "sqm")
        self.assertEqual(tot[("Grade Separator", "K10")]["text"], "=SUM(K4:K8)")

    def test_recap_and_params(self):
        lines = {f["key_struct"]: f for f in db.facts_for(self.c, "abstract_line", "amount")}
        refs = {f["key_struct"]: f["value"] for f in db.facts_for(self.c, "abstract_line", "source_ref")}
        for r in self.truth["recap"]:
            self.assertAlmostEqual(float(lines[f"RECAP!R{r['row']}"]["value"]), r["amount"], places=2)
            self.assertEqual(refs[f"RECAP!R{r['row']}"].split("!")[0], r["sheet"])
        p = {f["attribute"]: f for f in db.facts_for(self.c, "param")}
        self.assertAlmostEqual(float(p["tpc_cr"]["value"]), self.truth["tpc_rs"] / 1e7, places=4)
        self.assertEqual(f"{p['tpc_cr']['sheet']}!{p['tpc_cr']['cell']}", self.truth["tpc_cell"])
        self.assertAlmostEqual(float(p["civil_cost_cr"]["value"]), self.truth["civil_cost_rs"] / 1e7, places=4)
        self.assertEqual(float(p["gst_pct"]["value"]), self.truth["gst_pct"])
        self.assertEqual(f"{p['project_length_km']['sheet']}!{p['project_length_km']['cell']}", self.truth["project_length_cell"])

    def test_structures(self):
        got = defaultdict(dict)
        for f in db.facts_for(self.c, "structure"):
            got[(f["sheet"], f["key_chainage_m"])][f["attribute"]] = f["value"]
        n = 0
        for sheet, s in self.truth["structure_sheets"].items():
            for row in s["rows"]:
                g = got[(sheet, row["chainage_m"])]
                self.assertEqual(g["type"], row["type"])
                self.assertEqual(float(g["nspans"]), row["nspans"])
                self.assertAlmostEqual(float(g["span_m"]), row["span_m"])
                self.assertAlmostEqual(float(g["amount"]), row["amount"], places=1)
                if "width_m" in row:
                    self.assertAlmostEqual(float(g["width_m"]), row["width_m"])
                n += 1
        self.assertEqual(self.st["structures"], n)


class EstimateClean(unittest.TestCase):
    def test_no_defects(self):
        c, st = run("synth_clean")
        self.assertEqual(st["cached_errors"], 0)
        self.assertEqual(db.facts_for(c, "xl_cell", "override"), [])


class Refs(unittest.TestCase):
    def test_refs(self):
        self.assertEqual(E.refs("='Abs-MCW'!G15+C6/10^7", "RECAP"), [("Abs-MCW", "G15"), ("RECAP", "C6")])
        self.assertEqual(E.refs("=SUM($G$5:G14)", "S"), [("S", "G5:G14")])
        self.assertEqual(E.refs('=MATCH("A1",Bridge!K39,0)+LOG10(2)', "S"), [("Bridge", "K39")])
        self.assertEqual(E.refs("='It''s'!A1", "S"), [("It's", "A1")])

    def test_overrides(self):
        rf = [("Amount",), ("=A1",), ("=A2",), (5,), ("=A4",), ("=A5",), ("Total",), (7,)]
        self.assertEqual(list(E.overrides(rf)), [(3, 0)])

    def test_bad_input_is_not_read(self):
        c = db.connect()
        did = db.insert_document(c, sha256="-", rel_path="x", role="COST_ESTIMATE")
        st = E.extract(c, c.execute("SELECT * FROM document WHERE id=?", (did,)).fetchone(), __file__)
        self.assertEqual(st["not_read"], 1)


if __name__ == "__main__":
    unittest.main()
