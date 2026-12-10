"""C03-RPT: structure counts in every report count table / sentence and PATSC slide vs Schedule B (synthetic)."""
import tempfile, unittest, zipfile
from pathlib import Path

import pymupdf

from samanvay.extract import report_counts as RC
from tests._rulefix import Pkg, run
from tests.test_params import NS, slide


def make_pdf(path, pages):
    """pages: [[line, ...]]; a line is a str or a list of cells laid out on one baseline."""
    d = pymupdf.open()
    for lines in pages:
        p = d.new_page()
        for i, ln in enumerate(lines):
            for j, cell in enumerate([ln] if isinstance(ln, str) else ln):
                p.insert_text((50 + 110 * j if not isinstance(ln, str) else 50, 60 + 16 * i), cell, fontsize=9)
    d.save(path)


def make_pptx(path, slides):
    """slides: [[row, ...]]; a row is a str (paragraph) or a list of cells (table row)."""
    def body(rows):
        out = ""
        for r in rows:
            if isinstance(r, str):
                out += f'<p:sp><p:txBody><a:p><a:r><a:t>{r}</a:t></a:r></a:p></p:txBody></p:sp>'
            else:
                tcs = "".join(f'<a:tc><a:txBody><a:p><a:r><a:t>{c}</a:t></a:r></a:p></a:txBody></a:tc>' for c in r)
                out += f'<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr>{tcs}</a:tr></a:tbl></a:graphicData>' \
                       f'</a:graphic></p:graphicFrame>'
        return out
    with zipfile.ZipFile(path, "w") as z:
        ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(len(slides)))
        z.writestr("ppt/presentation.xml", f'<p:presentation {NS}><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>')
        rels = "".join(f'<Relationship Id="rId{i + 1}" Target="slides/slide{i + 1}.xml"/>' for i in range(len(slides)))
        z.writestr("ppt/_rels/presentation.xml.rels",
                   f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}'
                   '</Relationships>')
        for i, s in enumerate(slides):
            z.writestr(f"ppt/slides/slide{i + 1}.xml", slide(body(s)))


REPORT = [
    ["5. STRUCTURES",
     "Of the minor bridges, 2 new minor bridges are proposed.",                 # a part: not a count
     "Table S-1 Proposed structures",
     ["Sr.", "Structure", "Retain", "New", "Total"],
     ["1", "Minor Bridge", "1", "2 Nos.", "3 Nos."],                             # split columns summed: 3
     ["2", "Box Culvert", "-", "14 Nos.", "14 Nos."],                            # 14: wrong
     ["3", "Vehicular Underpass", "-", "2 Nos.", "2 Nos."]],
    ["Structures along the existing highway",
     "The existing road has 5 minor bridges and 7 box culverts.",               # existing inventory: ignored
     "Table S-2 Summary of features",
     ["Features", "Existing", "Proposed"],
     ["Major Bridges (Nos.)", "-", "2"],
     ["Minor Bridges (Nos.)", "5", "3"],
     ["Box Culverts (Nos.)", "7", "10"]],
    ["6. SUMMARY",
     "The project has 2 major bridges, 4 minor bridges and 10 box culverts."],  # 4 minor bridges: wrong
]
DECK = [
    ["Summary of proposed structures",
     ["Structure", "Proposed count"],
     ["Viaducts", "1"],                                            # major bridges 1 + viaducts 1 = 2
     ["Major bridges", "1"],
     ["Box culverts", "10"]],
    ["Underpasses", "Vehicular underpasses: 2", "Pedestrian underpasses: 3"],   # 3: wrong
]
FILLER = ["The road was inspected along its full length and the observations are recorded in the annexure.",
          "Each structure was visited by the team and photographs were taken of the deck and the abutments.",
          "Drainage outlets were checked for silting and the results were tabulated for each location."]
SENTENCE = "The project road has 16 minor bridges and 38 box culverts."


def pdf_counts(pages):
    with tempfile.TemporaryDirectory() as d:
        make_pdf(Path(d) / "r.pdf", pages)
        return [(k, n) for rows in RC._pdf(Path(d) / "r.pdf").values() for k, n, _, _ in rows]


def deck_counts(slides):
    with tempfile.TemporaryDirectory() as d:
        make_pptx(Path(d) / "d.pptx", slides)
        return [(k, n) for rows in RC._pptx(Path(d) / "d.pptx").values() for k, n, _, _ in rows]


def package(tmp, report=REPORT, deck=DECK):
    k = Pkg()
    for kind, n in (("MJB", 2), ("MNB", 3), ("BOX", 10), ("VUP", 2), ("PUP", 2)):
        for i in range(n):
            k.fact("SCHEDULE_B", "structure", "type", kind, struct=f"{kind}@{1000 * i}")
    for role, name, make, spec in (("MAIN_REPORT", "r.pdf", make_pdf, report), ("PATSC_PPT", "d.pptx", make_pptx, deck)):
        p = Path(tmp) / name
        make(p, spec)
        RC.extract(k.c, k.c.execute("SELECT * FROM document WHERE id=?", (k.doc(role),)).fetchone(), str(p))
    return k


class LoopCounts(unittest.TestCase):
    def test_text_counts(self):
        got = lambda t: [(k, n) for k, n, _ in RC.text_counts(t)]
        self.assertEqual(got("The project has 03 major bridges, 23 minor bridges and 48 box culverts."),
                         [("MJB", 3), ("MNB", 23), ("BOX", 48)])
        self.assertEqual(got("Major bridges 04, minor 17 are proposed."), [("MJB", 4), ("MNB", 17)])
        self.assertEqual(got("There are 17 minor bridges, of which 9 minor bridges are skewed and 08 new "
                             "minor bridges."), [("MNB", 17)])
        self.assertEqual(got("Minor Bridges 14 Nos. (Incl. 02 Retained Bridges)"), [])   # part named: abstain
        self.assertEqual(got("Minor Bridges 14 Nos. (all of single span)"), [("MNB", 14)])
        self.assertEqual(got("9 minor bridges are to be reconstructed."), [])
        self.assertEqual(got("LVUP | 1 x 9.50"), [])                     # span arrangement, not a count
        self.assertEqual(got("The existing road has 6 minor bridges. The proposed road has 23 minor bridges."),
                         [("MNB", 23)])
        self.assertEqual(got("Out of 14 minor bridges, 9 are skewed."), [("MNB", 14)])
        self.assertEqual(got("The project has 5 VUPs and 3 PUPs."), [("VUP", 5), ("PUP", 3)])

    def test_inventory_and_survey_are_existing_side(self):
        got = lambda t: [(k, n) for k, n, _ in RC.text_counts(t)]
        self.assertEqual(got("Structure inventory: There are 16 minor bridges on the project road."), [])
        self.assertEqual(got("As per the condition survey, 16 minor bridges are in poor condition."), [])
        self.assertEqual(got("At present 4 box culverts exist."), [])
        self.assertEqual(got("Proposed structures: 15 minor bridges and 41 box culverts."), [("MNB", 15), ("BOX", 41)])

    def test_split_verb_after_counts(self):
        got = lambda t: [(k, n) for k, n, _ in RC.text_counts(t)]
        self.assertEqual(got("Minor bridges 5 nos and Box culverts 9 nos. are proposed for widening."), [])
        self.assertEqual(got("Major bridges 2 nos. shall be retained and rehabilitated."), [])
        self.assertEqual(got("Minor bridges 5 nos and Box culverts 9 nos. are proposed."), [("MNB", 5), ("BOX", 9)])

    def test_table_rows(self):
        rows = ["Sr. Structure Retain Widening New Total", "1 Major Bridge 01 - 03 Nos. 04 Nos.",
                "Vehicular", "2 - - 08 Nos. 08 Nos.", "Underpass", "3 Minor Bridge 02 - 09 Nos. 17 Nos."]
        self.assertEqual([(k, n) for k, n, _ in RC.table_rows(rows)], [("MJB", 4), ("VUP", 8)])   # 2+0+9 != 17

    def test_existing_table_continues_on_next_page(self):
        head = "Widening of Example Road Section"                       # running header on every page
        pages = [[head, "Table S-3 Structure inventory of the existing road", ["Sr.", "Type", "Nos."],
                  ["1", "Major Bridge", "2"], ["2", "Minor Bridge", "16"]],
                 [head, ["3", "Box Culvert", "31"], ["4", "Pipe Culvert", "27"]],            # same table continues
                 [head, "Table S-4 Proposed structures", ["1", "Box Culvert", "44"], ["2", "Pipe Culvert", "6"]]]
        with tempfile.TemporaryDirectory() as d:
            make_pdf(Path(d) / "r.pdf", pages)
            got = {p: [(k, n) for k, n, _, _ in rows] for p, rows in RC._pdf(Path(d) / "r.pdf").items()}
        self.assertEqual(got, {1: [], 2: [], 3: [("BOX", 44), ("PIPE", 6)]})

    def test_section_context_existing_side(self):
        self.assertEqual(pdf_counts([["STRUCTURE INVENTORY AND CONDITION SURVEY"], [SENTENCE]]), [])
        self.assertEqual(pdf_counts([["Condition Survey"] + FILLER + [SENTENCE]]), [])
        self.assertEqual(pdf_counts([["Condition Survey"] + FILLER + ["6. Proposed Structures", SENTENCE]]),
                         [("MNB", 16), ("BOX", 38)])                     # control: a new section is read
        self.assertEqual(RC.text_counts("The condition of 10 minor bridges was found to be fair."), [])

    def test_sub_total_titles(self):
        rows = [["1", "Minor Bridge", "4"], ["2", "Box Culvert", "9"]]
        for title in ("Bridges proposed for widening", "Structures to be reconstructed", "List of new structures"):
            self.assertEqual(pdf_counts([["8. WORKS", title] + rows]), [], title)
            self.assertEqual(deck_counts([[title] + rows]), [], title)
        self.assertEqual(pdf_counts([["8. WORKS", "Table S-5 Proposed structures"] + rows]), [("MNB", 4), ("BOX", 9)])
        self.assertEqual(deck_counts([["Proposed structures"] + rows]), [("MNB", 4), ("BOX", 9)])

    def test_parenthesised_parts_and_sizes(self):
        for t in ("Minor bridges 8 Nos. (reconstruction), 4 Nos. (widening).",
                  "Major bridge 1 No. (new) and major bridge 2 Nos. (widening)",
                  "Box culverts 3 Nos. of 2x2 and 5 Nos. of 3x3"):
            self.assertEqual(RC.text_counts(t), [], t)

    def test_existing_details_heading(self):
        for head in ("Details of Existing Structures", "EXISTING STRUCTURE DETAILS"):
            self.assertEqual(pdf_counts([[head] + FILLER + [SENTENCE]]), [], head)

    def test_parts_and_changes_in_sentences(self):
        for t in ("In the bypass section, 3 minor bridges are proposed.",
                  "Between km 10 and km 20, 4 box culverts are proposed.",
                  "Pipe culverts 40 Nos. are to be converted to box culverts.",
                  "Minor bridges 4 nos. (dismantled and rebuilt)",
                  "The feasibility report had proposed 6 minor bridges",
                  "There are 2 major bridges which are in good shape",
                  "Further 2 major bridges at new locations",
                  "The LHS carriageway has 4 minor bridges and RHS has 6",
                  "VUP 2 Nos. of 12 m span and VUP 3 Nos. of 20 m span"):
            self.assertEqual(RC.text_counts(t), [], t)
        self.assertEqual([(k, n) for k, n, _ in RC.text_counts("The project has 3 minor bridges.")], [("MNB", 3)])

    def test_two_counts_of_one_family_give_nothing(self):
        k = Pkg()
        for kind, n in (("BOX", 4), ("PIPE", 2), ("VUP", 1)):
            for i in range(n):
                k.fact("SCHEDULE_B", "structure", "type", kind, struct=f"{kind}@{1000 * i}")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.pdf"
            make_pdf(p, [["Table S-6 Proposed structures", ["Box Culvert (Single Cell)", "20"],
                          ["Box Culvert (Double Cell)", "10"], ["Pipe Culvert", "15"]],
                         ["4. GRADE SEPARATORS", "VUP 2 Nos. of 12 m span and VUP 3 Nos. of 20 m span."],
                         ["5. BRIDGES", "The LHS carriageway has 4 minor bridges and RHS has 6."]])
            RC.extract(k.c, k.c.execute("SELECT * FROM document WHERE id=?", (k.doc("MAIN_REPORT"),)).fetchone(), str(p))
        res = run(k.c, k.run, "C03-RPT")
        self.assertEqual(res.get("FINDING", []), [])

    def test_rule_group_and_duplicates(self):
        k = Pkg()
        for kind, n in (("BOX", 3), ("CULVERT", 5), ("VUP", 1), ("LVUP", 1)):
            for i in range(n):
                k.fact("SCHEDULE_B", "structure", "type", kind, struct=f"{kind}@{1000 * i}")
        f = lambda page, kind, n: k.fact("MAIN_REPORT", "report_structure_count", "stated_count", n, page=page,
                                         struct=kind)
        f(1, "BOX", 2)                            # sub-type count vs untyped culverts listed: not compared
        f(2, "CULVERT", 8)                        # explicit group count = 3 + 5: pass
        f(3, "CULVERT", 9)                        # explicit group count wrong: one finding
        f(4, "VUP", 4); f(4, "LVUP", 5)           # one family, one location: one finding
        f(6, "VUP", 6); f(6, "VUP", 7)            # two counts of one type on a page: page not compared
        f(5, "BOX", 20); f(5, "BOX", 10); f(5, "PIPE", 15)   # single / double cell box rows: page not compared
        res = run(k.c, k.run, "C03-RPT")
        msgs = sorted(r["message"] for r in res["FINDING"])
        self.assertEqual(len([m for m in msgs if "page 3 states 9 culverts" in m]), 1, msgs)
        self.assertEqual(len([m for m in msgs if "page 3 states 9 culverts" in m]), 1, msgs)
        self.assertEqual(len([m for m in msgs if "page 4" in m]), 1, msgs)
        self.assertEqual(len(msgs), 2, msgs)     # nothing from pages 1, 2, 5, 6

    def test_report_and_deck_vs_schedule_b(self):
        with tempfile.TemporaryDirectory() as d:
            k = package(d)
        got = sorted((f["source_role"], f["page"], f["key_struct"], int(f["value"])) for f in
                     k.c.execute("SELECT f.*, e.page FROM fact f JOIN extract e ON e.id=f.extract_id "
                                 "WHERE f.entity='report_structure_count'"))
        self.assertEqual(got, sorted([
            ("MAIN_REPORT", 1, "MNB", 3), ("MAIN_REPORT", 1, "BOX", 14), ("MAIN_REPORT", 1, "VUP", 2),
            ("MAIN_REPORT", 3, "MJB", 2), ("MAIN_REPORT", 3, "MNB", 4), ("MAIN_REPORT", 3, "BOX", 10),
            ("MAIN_REPORT", 2, "MJB", 2), ("MAIN_REPORT", 2, "MNB", 3), ("MAIN_REPORT", 2, "BOX", 10),
            ("PATSC_PPT", 1, "BOX", 10), ("PATSC_PPT", 1, "MJB", 1), ("PATSC_PPT", 1, "VIADUCT", 1),
            ("PATSC_PPT", 2, "VUP", 2), ("PATSC_PPT", 2, "PUP", 3)]))     # no sub-total, no existing inventory
        res = run(k.c, k.run, "C03-RPT")
        msgs = sorted(r["message"] for r in res["FINDING"])
        has = lambda *parts: any(all(x in m for x in parts) for m in msgs)
        self.assertTrue(has("page 3 states 4 minor bridges", "lists 3"), msgs)          # sentence
        self.assertTrue(has("page 1 states 14 box culverts", "lists 10"), msgs)         # split-column table row
        self.assertTrue(has("PATSC", "page 2 states 3 pedestrian/cattle underpasses", "lists 2"), msgs)   # slide
        self.assertEqual(len(msgs), 3, msgs)
        # controls: sub-total sentence, existing inventory, matching sentence / summed row / existing|proposed table,
        # deck major bridges + viaduct: no finding
        self.assertFalse(has("major bridges") or has("vehicular underpasses") or has(" 2 minor") or has(" 5 minor"))
        self.assertGreaterEqual(len(res["PASS"]), 9)

    def test_clean_package_has_no_findings(self):
        fixed = [[ln.replace("4 minor", "3 minor") if isinstance(ln, str) else
                  [c.replace("14 Nos.", "10 Nos.") for c in ln] for ln in pg] for pg in REPORT]
        deck = [DECK[0], ["Underpasses", "Vehicular underpasses: 2", "Pedestrian underpasses: 2"]]
        with tempfile.TemporaryDirectory() as d:
            k = package(d, fixed, deck)
        res = run(k.c, k.run, "C03-RPT")
        self.assertEqual([r["message"] for r in res.get("FINDING", [])], [])
        self.assertGreater(len(res["PASS"]), 0)


if __name__ == "__main__":
    unittest.main()
