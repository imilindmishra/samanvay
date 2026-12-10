"""Hidden slide text, cost break-up reading and C07-SPLIT (per-km is not read), CVPD and value-first ADT for C36."""
import tempfile, unittest, zipfile
from pathlib import Path

import pymupdf

from samanvay import db, ingest
from samanvay.extract import params as P
from tests._rulefix import Pkg, keys, run
from tests.test_params import NS, run as extract

EMU = 12700  # per point


def sp(x, y, w, h, text, hidden=False, sid=2):
    hid = ' hidden="1"' if hidden else ""
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="t"{hid}/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            f'<p:spPr><a:xfrm><a:off x="{x * EMU}" y="{y * EMU}"/><a:ext cx="{w * EMU}" cy="{h * EMU}"/></a:xfrm></p:spPr>'
            f'<p:txBody><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>')


def pic(x, y, w, h):
    return (f'<p:pic><p:nvPicPr><p:cNvPr id="9" name="img"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill/>'
            f'<p:spPr><a:xfrm><a:off x="{x * EMU}" y="{y * EMU}"/><a:ext cx="{w * EMU}" cy="{h * EMU}"/></a:xfrm></p:spPr></p:pic>')


def grp(off, ext, choff, chext, body):
    """Group whose children are drawn in child space choff/chext, mapped onto off/ext on the slide."""
    return (f'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="5" name="g"/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm>'
            f'<a:off x="{off[0] * EMU}" y="{off[1] * EMU}"/><a:ext cx="{ext[0] * EMU}" cy="{ext[1] * EMU}"/>'
            f'<a:chOff x="{choff[0] * EMU}" y="{choff[1] * EMU}"/><a:chExt cx="{chext[0] * EMU}" cy="{chext[1] * EMU}"/>'
            f'</a:xfrm></p:grpSpPr>{body}</p:grpSp>')


def table(rows):
    tr = "".join("<a:tr>" + "".join(f"<a:tc><a:txBody><a:p><a:r><a:t>{c}</a:t></a:r></a:p></a:txBody></a:tc>" for c in r)
                 + "</a:tr>" for r in rows)
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="7" name="tb"/><p:cNvGraphicFramePr/><p:nvPr/>'
            f'</p:nvGraphicFramePr><p:xfrm><a:off x="0" y="0"/><a:ext cx="{400 * EMU}" cy="{200 * EMU}"/></p:xfrm>'
            f'<a:graphic><a:graphicData><a:tbl>{tr}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


RELS = '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
DEFAULT_MAP = dict(bg1="lt1", tx1="dk1", bg2="lt2", tx2="dk2", accent1="accent1", accent2="accent2", accent3="accent3",
                   accent4="accent4", accent5="accent5", accent6="accent6", hlink="hlink", folHlink="folHlink")


def rel(i, kind, target):
    return f'<Relationship Id="rId{i}" Type="{RT}{kind}" Target="{target}"/>'


def deck(path, *slides, clr_map=DEFAULT_MAP, theme=None, fills="", slide_ovr="", layout_ovr="", extra=None):
    """Deck with slide -> layout -> master (clr_map; None: no master chain) -> theme2.xml (theme colours, fill styles
    xml) when theme is given; extra = {part: xml} written as is."""
    attrs = lambda m: " ".join(f'{k}="{v}"' for k, v in m.items())
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("ppt/presentation.xml", f'<p:presentation {NS}><p:sldIdLst>' + "".join(
            f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(len(slides))) + '</p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels",
                   RELS.format("".join(rel(i + 1, "slide", f"slides/slide{i + 1}.xml") for i in range(len(slides)))))
        for i, body in enumerate(slides):
            z.writestr(f"ppt/slides/slide{i + 1}.xml",
                       f'<p:sld {NS}><p:cSld><p:spTree>{body}</p:spTree></p:cSld>{slide_ovr}</p:sld>')
            if clr_map is not None:
                z.writestr(f"ppt/slides/_rels/slide{i + 1}.xml.rels",
                           RELS.format(rel(1, "slideLayout", "../slideLayouts/slideLayout1.xml")))
        if clr_map is not None:
            z.writestr("ppt/slideLayouts/slideLayout1.xml", f'<p:sldLayout {NS}><p:cSld/>{layout_ovr}</p:sldLayout>')
            z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels",
                       RELS.format(rel(1, "slideMaster", "../slideMasters/slideMaster1.xml")))
            z.writestr("ppt/slideMasters/slideMaster1.xml",
                       f'<p:sldMaster {NS}><p:cSld/><p:clrMap {attrs(clr_map)}/></p:sldMaster>')
            if theme is not None:
                z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels",
                           RELS.format(rel(1, "theme", "../theme/theme2.xml")))
                z.writestr("ppt/theme/theme2.xml", f'<a:theme {NS}><a:themeElements><a:clrScheme name="t">' + "".join(
                    f'<a:{k}><a:srgbClr val="{v}"/></a:{k}>' for k, v in theme.items())
                    + f'</a:clrScheme><a:fmtScheme name="f">{fills}</a:fmtScheme></a:themeElements></a:theme>')
        for part, xml in (extra or {}).items():
            z.writestr(part, xml)


class HiddenSlideText(unittest.TestCase):
    def test_covered_and_hidden_text_not_read(self):
        body = (sp(100, 100, 200, 50, "UNDER PICTURE design speed 60 km/h")     # covered by the picture below
                + sp(400, 100, 150, 50, "BESIDE design speed 100 km/h")          # beside the picture
                + sp(10, 10, 80, 20, "HIDDEN design speed 50 km/h", hidden=True)
                # group: child space 0..1000 mapped onto slide 100..300; child box 50..550 -> slide 110..210 (covered)
                + grp((100, 100), (200, 100), (0, 0), (1000, 500), sp(50, 50, 500, 200, "GROUPED UNDER"))
                # same child box in a group placed elsewhere on the slide: visible
                + grp((600, 300), (200, 100), (0, 0), (1000, 500), sp(50, 50, 500, 200, "GROUPED ELSEWHERE"))
                + pic(90, 90, 250, 120)
                + sp(120, 110, 100, 30, "ABOVE PICTURE"))                       # later in z-order: on top
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            deck(p, body)
            texts = [t for _, t, _ in P.pptx_lines(p)]
            ing, n = ingest._pptx_text(p)
        self.assertEqual(texts, ["BESIDE design speed 100 km/h", "GROUPED ELSEWHERE", "ABOVE PICTURE"])
        self.assertEqual(n, 1)
        for gone in ("UNDER PICTURE", "HIDDEN", "GROUPED UNDER"):
            self.assertNotIn(gone, ing)
        self.assertIn("ABOVE PICTURE", ing)

    def test_partly_covered_text_still_read(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            deck(p, sp(100, 100, 200, 50, "HALF COVERED") + pic(200, 100, 300, 50))   # 50 % under the picture
            self.assertEqual([t for _, t, _ in P.pptx_lines(p)], ["HALF COVERED"])


class HiddenSlide(unittest.TestCase):
    def test_hidden_slide_not_read_numbering_kept(self):
        with tempfile.TemporaryDirectory() as d:
            a, p = Path(d) / "a.pptx", Path(d) / "deck.pptx"
            deck(a, sp(10, 10, 100, 20, "SLIDE ONE"), sp(10, 10, 100, 20, "HIDDEN SLIDE"), sp(10, 10, 100, 20, "SLIDE THREE"))
            with zipfile.ZipFile(a) as zi, zipfile.ZipFile(p, "w") as zo:
                for n in zi.namelist():
                    b = zi.read(n)
                    zo.writestr(n, b.replace(b"<p:sld ", b'<p:sld show="0" ') if n.endswith("slide2.xml") else b)
            with zipfile.ZipFile(p) as z:
                self.assertEqual([no for no, _ in ingest.pptx_slides(z)], [1, 3])
            texts = [t for _, t, _ in P.pptx_lines(p)]
        self.assertEqual(texts, ["SLIDE ONE", "SLIDE THREE"])

    def test_show_false_slide_not_read(self):
        with tempfile.TemporaryDirectory() as d:
            a, p = Path(d) / "a.pptx", Path(d) / "deck.pptx"
            deck(a, sp(10, 10, 100, 20, "SLIDE ONE"), sp(10, 10, 100, 20, "HIDDEN SLIDE"))
            with zipfile.ZipFile(a) as zi, zipfile.ZipFile(p, "w") as zo:
                for n in zi.namelist():
                    b = zi.read(n)
                    zo.writestr(n, b.replace(b"<p:sld ", b'<p:sld show="false" ') if n.endswith("slide2.xml") else b)
            with zipfile.ZipFile(p) as z:
                self.assertEqual([no for no, _ in ingest.pptx_slides(z)], [1])
            self.assertEqual([t for _, t, _ in P.pptx_lines(p)], ["SLIDE ONE"])
            self.assertEqual(ingest._pptx_text(p)[1], 2)


def cost_pdf(path, lines, rows=()):
    """One page: text lines, then a ruled 3-column table; a row's label may wrap (label line 1 above the serial and
    amount, line 2 below them, as a vertically centred table cell prints)."""
    d = pymupdf.open()
    pg = d.new_page(width=595, height=842)
    y = 60
    for t in lines:
        pg.insert_text((40, y), t, fontsize=9)
        y += 14
    y += 10
    for serial, label, amount in rows:
        for x0, x1 in ((40, 60), (60, 330), (330, 450)):
            pg.draw_rect(pymupdf.Rect(x0, y, x1, y + 40), color=(0, 0, 0), width=0.5)
        pg.insert_text((42, y + 22), serial, fontsize=9)
        pg.insert_text((332, y + 22), amount, fontsize=9)
        for k, part in enumerate(label.split("\n")):
            pg.insert_text((62, y + (22 if "\n" not in label else 10 + 24 * k)), part, fontsize=9)
        y += 40
    d.save(path)


class CostLines(unittest.TestCase):
    def comp(self, text, ctx=None):
        return [(a, v, u) for _, a, v, u, _ in P.match_cost(text, ctx)]

    def test_line_forms(self):
        self.assertEqual(self.comp("7 Sub Estimate No. 8 : Grade Separated Structure Rs. 48,23,15,906"),
                         [("grade_separated", "482315906", "INR")])
        self.assertEqual(self.comp("12 | Bus Bays | 0.75", "cr"), [("bus_bay", "0.75", "INR Cr")])
        self.assertEqual(self.comp("12 | Bus Bays | 0.75"), [])                    # no cost header: not money
        self.assertEqual(self.comp("Cost for Environmental Mitigation Measures 14.2 Cr."),
                         [("environment", "14.2", "INR Cr")])
        self.assertEqual(self.comp("Junction improvement Rs 245 lakh"), [("junction", "245", "INR lakh")])
        self.assertEqual(self.comp("Junctions below Grade Separated Structures | 3.10", "cr"), [])  # two components
        self.assertEqual(self.comp("Total Civil Cost | 512.40", "cr"), [])
        self.assertEqual(self.comp("Bus bay @ Rs 12,00,000"), [])
        self.assertEqual(self.comp("Number of junctions | 23", "cr"), [])
        self.assertEqual(self.comp("Flyover | 61.19 | 59.19 | 2.00", "cr"), [])     # several figures: not a break-up row
        self.assertEqual(P.money_context("Sr. No. | Description | Amount (Rs. in Cr.)", None), "cr")
        self.assertEqual(P.money_context("Description Amount (Rs.)", None), "rs")
        self.assertEqual(P.money_context("Abstract of Civil Cost:", None), "")

    def test_traffic_patterns(self):
        hit = lambda s: {(a, v) for e, a, v, _, _ in P.match_line(s) if e == "param"}
        self.assertEqual(hit("8412 ADT"), {("aadt_veh", 8412)})
        self.assertEqual(hit("2031 AADT projection"), set())                       # a year, not a count
        self.assertEqual(hit("CVPD - 233"), {("cvpd", 233)})
        self.assertEqual(hit("231 CVPD"), {("cvpd", 231)})
        self.assertNotIn("cvpd", {a for a, _ in hit("CVPD (PCU)= 10184")})   # a PCU figure, not vehicles

    def test_pdf_wrapped_rows_read_from_table(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "main.pdf"
            cost_pdf(p, ["Summary of the Project Cost"],
                     [("Sr.", "Description", "Amount (Rs.)"),
                      ("3", "Sub Estimate No. 3 : Bus Bay", "Rs. 72,10,455"),
                      ("4", "Sub Estimate No. 4 : Road Work - Service Road At\nStructures and Approaches", "Rs. 61,20,33,810")])
            c, st = extract(p, "MAIN_REPORT")
        got = {(f["key_struct"], f["value"], f["unit"]) for f in db.facts_for(c, "cost_component")}
        self.assertEqual(got, {("bus_bay", "7210455", "INR"), ("service_road", "612033810", "INR")})
        self.assertEqual(st["table_pages"], 1)

    def test_pptx_table_under_cost_header(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            deck(p, sp(10, 10, 300, 20, "Abstract of Civil Cost:") + table(
                [["Sr. No.", "Description", "Amount (Cr.)"], ["7", "Grade Separated Structure", "48.23"],
                 ["8", "Junction Development", "3.41"]]), table([["17", "Bus Bays", "0.72"]]))
            c, _ = extract(p, "PATSC_PPT")
        got = {(f["key_struct"], f["value"], f["unit"], f["page"]) for f in db.facts_for(c, "cost_component")}
        # slide 2 has no cost header: its bare figure is not read as money
        self.assertEqual(got, {("grade_separated", "48.23", "INR Cr", 1), ("junction", "3.41", "INR Cr", 1)})


def estimate(p, rows, sheet="RECAP (HAM)"):
    for i, (label, amount) in enumerate(rows, 4):
        p.fact("COST_ESTIMATE", "abstract_line", "amount", amount, sheet=sheet, cell=f"C{i}", struct=f"{sheet}!R{i}",
               unit="INR", text=label)


class C07Split(unittest.TestCase):
    def setUp(self):
        self.p = Pkg()
        for sheet in ("RECAP (HAM)", "RECAP (EPC)"):
            estimate(self.p, [("Sub Estimate No. 8 : Grade Separated Structure", "482315906.40"),
                              ("Sub Estimate No. 14 : Junction Development", "34112876.95"),
                              ("Cost for Environmental Mitigation Measures", "142118030")], sheet)

    def comp(self, role, comp, value, unit, page):
        self.p.fact(role, "cost_component", "amount", value, unit=unit, struct=comp, page=page, text=f"{comp} {value}")

    def test_planted_component_mismatch_flagged(self):
        self.comp("MAIN_REPORT", "grade_separated", "483215906", "INR", 40)        # digits transposed
        self.comp("MAIN_REPORT", "junction", "34112877", "INR", 40)               # rounded to the rupee: agrees
        self.comp("PATSC_PPT", "grade_separated", "48.23", "INR Cr", 20)           # crore, 2 decimals: agrees
        self.comp("PATSC_PPT", "environment", "1421.18", "INR lakh", 20)           # lakh: agrees
        out = run(self.p.c, self.p.run, "C07-SPLIT")
        self.assertEqual(keys(out), ["cost:grade_separated@MAIN_REPORT"])
        f = out["FINDING"][0]
        self.assertIn("483215906", f["observed_value"])
        self.assertIn("RECAP (HAM)!C4", f["required_value"])
        sides = {s for (s,) in self.p.c.execute("SELECT side FROM evidence WHERE finding_id=?", (f["id"],))}
        self.assertEqual(sides, {"A", "B"})
        self.assertEqual(sorted(keys(out, "PASS")), ["cost:environment@PATSC_PPT", "cost:grade_separated@PATSC_PPT",
                                                     "cost:junction@MAIN_REPORT"])

    def test_same_amount_other_grouping_not_flagged(self):
        self.comp("MAIN_REPORT", "grade_separated", "482315906", "INR", 40)        # printed 48,23,15,906 or 482,315,906
        self.comp("MAIN_REPORT", "environment", "14.2118", "INR Cr", 41)
        out = run(self.p.c, self.p.run, "C07-SPLIT")
        self.assertEqual(keys(out), [])
        self.assertEqual(len(out["PASS"]), 2)

    def test_crore_rounding_is_not_a_licence(self):
        self.comp("PATSC_PPT", "junction", "3.42", "INR Cr", 20)                   # 3.4113 rounds to 3.41
        self.assertEqual(keys(run(self.p.c, self.p.run, "C07-SPLIT")), ["cost:junction@PATSC_PPT"])

    def test_ambiguous_estimate_component_abstains(self):
        estimate(self.p, [("Junction Development", "34112876.95"), ("Junction improvement (minor)", "1250000")], "Abs")
        self.comp("MAIN_REPORT", "junction", "99999999", "INR", 40)
        out = run(self.p.c, self.p.run, "C07-SPLIT")
        self.assertEqual(keys(out), [])
        self.assertEqual(keys(out, "NOT_VERIFIABLE"), ["cost:junction@MAIN_REPORT"])

    def test_nothing_to_compare(self):
        out = run(self.p.c, self.p.run, "C07-SPLIT")
        self.assertEqual(len(out["NOT_VERIFIABLE"]), 1)


class TrafficSections(unittest.TestCase):
    def test_cvpd_and_adt_copy_errors(self):
        p = Pkg()
        for v in ("8412", "5120"):
            p.fact("TRAFFIC_REPORT", "param", "aadt_veh", v, page=12)
        for v in ("233", "1910"):
            p.fact("TRAFFIC_REPORT", "param", "cvpd", v, page=12)
        p.fact("PATSC_PPT", "param", "aadt_veh", "8408", page=7, text="8408 ADT")    # section figure off by 4
        p.fact("PATSC_PPT", "param", "cvpd", "231", page=7, text="231 CVPD")         # off by 2
        p.fact("PATSC_PPT", "param", "cvpd", "1910", page=7, text="1910 CVPD")       # agrees
        out = run(p.c, p.run, "C36")
        self.assertEqual(keys(out), ["traffic:aadt_veh@PATSC_PPT", "traffic:cvpd@PATSC_PPT"])
        cv = [f for f in out["FINDING"] if "cvpd" in f["fingerprint"]][0]
        self.assertIn("231", cv["message"])
        self.assertNotIn("1,910", cv["message"])



class LeadFixesGoal1a(unittest.TestCase):
    """Lead safety fixes after the final goal-1a verification (goal BLOCKED)."""
    def test_in_before_rupee_header(self):
        from samanvay.extract.params import header_unit
        for h, u in (("Amount (in Rs. Crore)", "cr"), ("Cost (in Rs. Cr.)", "cr"), ("Amount (in Rs. Lakhs)", "lakh"),
                     ("Amount in Rs Lakh", "lakh"), ("Cost in INR Crore", "cr"), ("Amount (Rs)", "rs")):
            self.assertEqual(header_unit(h), u, h)

    def test_per_km_totals_not_read(self):
        from samanvay.extract.params import match_line
        for line in ("Total Project Cost per km: Rs 9.83 Cr", "Total project cost (per km) 9.83 Crore",
                     "Civil Construction Cost/km 9.83 Cr", "Civil cost / km Rs 9.83 Cr"):
            self.assertEqual(match_line(line), [], line)
        self.assertEqual([m[1] for m in match_line("Total Project Cost: Rs 1234.56 Cr")], ["tpc_cr"])

    def test_cvpd_financial_year_and_small_numbers(self):
        from samanvay.extract.params import match_line
        cv = lambda t: [m[2] for m in match_line(t) if m[1] == "cvpd"]
        self.assertEqual(cv("CVPD (2024-25) 1910"), [1910])
        self.assertEqual(cv("CVPD (FY 2024-25) 1910"), [1910])
        self.assertEqual(cv("CVPD 12"), [])


class HiddenTextLeftover(unittest.TestCase):
    """Text not shown on a slide is never project data, but the leftover-text check (C29) still reports it."""
    def test_hidden_text_only_for_c29(self):
        import sys; sys.path.insert(0, str(Path(__file__).parent))
        from _rulefix import Pkg, run
        pkg = Pkg()
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            deck(p, coloured("Project length 7.25 km, Alpha to Beta section of NH-999", fill="bg1", font="lt1")
                 + coloured("Four-laning of NH-12, project length 12.5 km", x=100))
            stats = P.extract(pkg.c, pkg.c.execute("SELECT * FROM document WHERE id=?",
                                                   (pkg.doc("PATSC_PPT"),)).fetchone(), p)
        self.assertEqual(stats.get("hidden_lines"), 1)
        lengths = [float(f["value"]) for f in db.facts_for(pkg.c, "param", "project_length_km")]
        self.assertEqual(lengths, [12.5])                           # the hidden 7.25 km is not read as data
        pkg.fact("MAIN_REPORT", "page", "text", "Four-laning of NH-12 from Gamma to Delta", page=1)
        got = run(pkg.c, pkg.run, "C29")
        f = [r for r in got.get("FINDING", []) if "NH-999" in r["fingerprint"]]
        self.assertEqual(len(f), 1)
        self.assertIn("not shown", f[0]["observed_value"])

if __name__ == "__main__":
    unittest.main()


# ---------- round 2 ----------
MC = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'


def alt(choice, fallback):
    return (f'<mc:AlternateContent {MC}><mc:Choice Requires="a14">{choice}</mc:Choice>'
            f'<mc:Fallback>{fallback}</mc:Fallback></mc:AlternateContent>')


def clr(c):
    """'bg1' -> schemeClr, '#FFFFFF' -> srgbClr, 'lt1/lumMod' -> schemeClr with a lumMod modifier."""
    if c.startswith("#"):
        return f'<a:srgbClr val="{c[1:]}"/>'
    name, _, mod = c.partition("/")
    return f'<a:schemeClr val="{name}">' + (f'<a:{mod} val="50000"/>' if mod else "") + '</a:schemeClr>'


def coloured(text, fill=None, font=None, runs=None, x=10, ref=("1", "accent1")):
    """Text box with an optional spPr solid fill and p:style (fillRef ref = (idx, colour), fontRef font colour);
    runs = [(text, run colour or None)]."""
    runs = runs or [(text, None)]
    rr = "".join(f'<a:r><a:rPr lang="en-US">' + (f'<a:solidFill>{clr(c)}</a:solidFill>' if c else "")
                 + f'</a:rPr><a:t>{t}</a:t></a:r>' for t, c in runs)
    style = (f'<p:style><a:lnRef idx="2">{clr("accent1")}</a:lnRef><a:fillRef idx="{ref[0]}">{clr(ref[1])}</a:fillRef>'
             f'<a:effectRef idx="0">{clr("accent1")}</a:effectRef><a:fontRef idx="minor">{clr(font)}</a:fontRef></p:style>'
             if font else "")
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="3" name="r"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm>'
            f'<a:off x="{x * EMU}" y="0"/><a:ext cx="{50 * EMU}" cy="{20 * EMU}"/></a:xfrm>'
            + (f'<a:solidFill>{clr(fill)}</a:solidFill>' if fill else "")
            + f'</p:spPr>{style}<p:txBody><a:bodyPr/><a:lstStyle/><a:p>{rr}</a:p></p:txBody></p:sp>')


def read(*slides, **kw):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "deck.pptx"
        deck(p, *slides, **kw)
        return [t for _, t, _ in P.pptx_lines(p)], ingest._pptx_text(p)


class AlternateContent(unittest.TestCase):
    def test_wrapped_text_read_once(self):
        texts, (ing, _) = read(alt(sp(10, 10, 100, 20, "MATH BOX"), sp(10, 10, 100, 20, "MATH BOX")))
        self.assertEqual(texts, ["MATH BOX"])
        self.assertEqual(ing.count("MATH BOX"), 1)

    def test_fallback_when_no_choice(self):
        body = f'<mc:AlternateContent {MC}><mc:Fallback>{sp(10, 10, 100, 20, "FALLBACK")}</mc:Fallback></mc:AlternateContent>'
        self.assertEqual(read(body)[0], ["FALLBACK"])

    def test_wrapped_picture_still_covers(self):
        texts, _ = read(sp(100, 100, 100, 40, "UNDER WRAPPED PICTURE") + alt(pic(90, 90, 200, 80), pic(90, 90, 200, 80)))
        self.assertEqual(texts, [])


class SameColourText(unittest.TestCase):
    def test_text_in_fill_colour_not_read(self):
        texts, (ing, _) = read(coloured("WHITE ON WHITE", fill="bg1", font="lt1")           # template text: invisible
                               + coloured("DARK ON WHITE", fill="bg1", runs=[("DARK ON WHITE", "tx1")], x=100)
                               + coloured("LIGHT ON ACCENT", fill="accent1", font="lt1", x=200)
                               + coloured("NO FILL", font="lt1", x=300)
                               + coloured("", fill="#FFFFFF", runs=[("HEX SAME", "#ffffff"), ("HEX OTHER", "#000000")], x=400))
        self.assertEqual(texts, ["DARK ON WHITE", "LIGHT ON ACCENT", "NO FILL", "HEX OTHER"])
        self.assertNotIn("WHITE ON WHITE", ing)

    def test_scheme_vs_hex_via_theme_and_modifiers(self):
        body = (coloured("", fill="bg1", runs=[("SCHEME VS HEX", "#FFFFFF")])
                + coloured("MODIFIED FILL", fill="bg1/lumMod", font="lt1", x=100)
                + coloured("SAME MODIFIER", fill="lt1/lumMod", runs=[("SAME MODIFIER", "bg1/lumMod")], x=200))
        self.assertEqual(read(body)[0], ["SCHEME VS HEX", "MODIFIED FILL"])                 # no theme: cannot tell
        self.assertEqual(read(body, theme={"lt1": "FFFFFF", "dk1": "000000"})[0], ["MODIFIED FILL"])


class SlideCount(unittest.TestCase):
    def test_page_count_includes_hidden_slides(self):
        with tempfile.TemporaryDirectory() as d:
            a, p = Path(d) / "a.pptx", Path(d) / "deck.pptx"
            deck(a, sp(10, 10, 100, 20, "ONE"), sp(10, 10, 100, 20, "TWO"), sp(10, 10, 100, 20, "THREE"))
            with zipfile.ZipFile(a) as zi, zipfile.ZipFile(p, "w") as zo:
                for n in zi.namelist():
                    b = zi.read(n)
                    zo.writestr(n, b.replace(b"<p:sld ", b'<p:sld show="0" ') if n.endswith("slide2.xml") else b)
            text, n = ingest._pptx_text(p)
        self.assertEqual(n, 3)
        self.assertNotIn("TWO", text)


class CostFalseAlarms(unittest.TestCase):
    def test_unit_costs_and_shares_are_not_components(self):
        for s in ("Each bus bay costs Rs 12 lakh", "Cost of one truck lay-bye Rs. 1.5 Cr", "GST on Junctions 0.61 Cr",
                  "Contingency on lighting Rs 0.2 Cr", "Bus bay (per unit) Rs 12 lakh", "Supervision charges on culverts Rs 1.1 Cr"):
            self.assertEqual(P.match_cost(s, "cr"), [], s)
        self.assertEqual([x[1] for x in P.match_cost("Junction Development Rs 2.41 Cr", None)], ["junction"])

    def test_money_context_ends_after_its_table(self):
        ctx = P.money_context("Sr. No. | Description | Amount (Cr.)", None)
        self.assertEqual(ctx, "cr")
        self.assertEqual(P.money_context("7 | Grade Separated Structure | 48.23", ctx), "cr")
        for end in ("", "Table 6.2 Project facilities", "Facility | Location | Side",
                    "The facilities proposed along the project road are listed below."):
            self.assertIsNone(P.money_context(end, ctx), end)
        self.assertIsNone(P.money_context("The abstract of cost of the project is given in Table 5", None))
        self.assertIsNone(P.header_unit("The abstract of cost of the project is given in Table 5"))

    def test_pptx_bare_figure_after_cost_table_not_money(self):
        texts = [(sp(10, 10, 300, 20, "Abstract of Civil Cost:")
                  + table([["Sr. No.", "Description", "Amount (Cr.)"], ["7", "Bus Bays", "0.72"]])
                  + sp(10, 300, 300, 20, "Facilities provided")
                  + table([["2", "Bus Bays", "4"]])),
                 sp(10, 10, 500, 20, "The abstract of cost of the project is given in Table 5") + table([["2", "Bus Bays", "4"]])]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            deck(p, *texts)
            c, _ = extract(p, "PATSC_PPT")
        got = [(f["value"], f["page"]) for f in db.facts_for(c, "cost_component")]
        self.assertEqual(got, [("0.72", 1)])

    def test_pdf_bare_figure_after_heading_not_money(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "main.pdf"
            cost_pdf(p, ["Item Amount (Rs. Cr.)", "Bus Bays 0.72", "Table 6.2 Project facilities", "2 Bus Bays 4"])
            c, _ = extract(p, "MAIN_REPORT")
        self.assertEqual([f["value"] for f in db.facts_for(c, "cost_component")], ["0.72"])


# ---------- round 3: colour map, master theme, fill style references ----------
def mapping(tag, **m):
    return f'<p:clrMapOvr><a:{tag} ' + " ".join(f'{k}="{v}"' for k, v in m.items()) + '/></p:clrMapOvr>'


INVERTED = {**DEFAULT_MAP, "bg1": "dk1", "tx1": "lt1", "bg2": "dk2", "tx2": "lt2"}
FILL_STYLES = ('<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:gradFill/>'
               '<a:solidFill><a:schemeClr val="phClr"><a:tint val="50000"/></a:schemeClr></a:solidFill></a:fillStyleLst>'
               '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:gradFill/></a:bgFillStyleLst>')


class ColourMap(unittest.TestCase):
    WHITE = staticmethod(lambda: coloured("BG1 FILL LT1 TEXT", fill="bg1", font="lt1"))

    def test_default_map_still_drops(self):
        self.assertEqual(read(self.WHITE())[0], [])

    def test_master_map_inverted_keeps(self):                        # renders white on black
        self.assertEqual(read(self.WHITE(), clr_map=INVERTED)[0], ["BG1 FILL LT1 TEXT"])

    def test_layout_and_slide_overrides(self):
        inv = dict(bg1="dk1", tx1="lt1", bg2="dk2", tx2="lt2")
        self.assertEqual(read(self.WHITE(), slide_ovr=mapping("overrideClrMapping", **inv))[0], ["BG1 FILL LT1 TEXT"])
        self.assertEqual(read(self.WHITE(), layout_ovr=mapping("overrideClrMapping", **inv))[0], ["BG1 FILL LT1 TEXT"])
        # slide says masterClrMapping: it inherits the map built so far (master + the layout's inverted override): kept
        self.assertEqual(read(self.WHITE(), layout_ovr=mapping("overrideClrMapping", **inv),
                              slide_ovr='<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>')[0], ["BG1 FILL LT1 TEXT"])

    def test_no_master_chain_keeps(self):
        self.assertEqual(read(self.WHITE(), clr_map=None)[0], ["BG1 FILL LT1 TEXT"])

    def test_theme_of_own_master(self):
        body = coloured("", fill="bg1", runs=[("HEX WHITE", "#FFFFFF")])
        stray = {"ppt/theme/theme1.xml": f'<a:theme {NS}><a:themeElements><a:clrScheme name="x"><a:lt1><a:srgbClr '
                                          f'val="FFFFFF"/></a:lt1></a:clrScheme></a:themeElements></a:theme>'}
        self.assertEqual(read(body, theme={"lt1": "F2F2F2"}, extra=stray)[0], ["HEX WHITE"])   # master's theme: off-white
        self.assertEqual(read(body, extra=stray)[0], ["HEX WHITE"])                          # master has no theme: unknown
        self.assertEqual(read(body, theme={"lt1": "FFFFFF"})[0], [])

    def test_fill_style_reference(self):
        got = lambda idx, **kw: read(coloured("REF", font="accent1", ref=(idx, "accent1")), **kw)[0]
        for idx in ("1", "1001"):                                     # plain solid fill of the ref colour
            self.assertEqual(got(idx, theme={"accent1": "4472C4"}, fills=FILL_STYLES), [], idx)
        for idx in ("0", "2", "3", "1002", "9"):                      # none / gradient / tinted / missing entry
            self.assertEqual(got(idx, theme={"accent1": "4472C4"}, fills=FILL_STYLES), ["REF"], idx)
        self.assertEqual(got("1"), ["REF"])                           # no theme: cannot tell


class CostFalseAlarmsRound3(unittest.TestCase):
    def test_header_unit_forms_and_unknown_unit_abstains(self):
        for head, unit in (("Sr. | Description | Amount (in Lakhs)", "lakh"), ("Item | Cost (In Crores)", "cr"),
                           ("Description Amount in Lakhs", "lakh"), ("Amount (₹ Cr.)", "cr"), ("Amount (Rs.)", "rs")):
            self.assertEqual(P.header_unit(head), unit, head)
        self.assertEqual(P.match_cost("1 | Bus Bays | 72.10", "lakh"), [("cost_component", "bus_bay", "72.10", "INR lakh",
                                                                         P.match_cost("1 | Bus Bays | 72.10", "lakh")[0][4])])
        for ctx in ("", "rs"):                                        # unit not known: no fact
            self.assertEqual(P.match_cost("1 Bus Bays 72.10", ctx), [], ctx)
        self.assertEqual(P.match_cost("1 Bus Bays 7210455", ""), [])  # a bare big figure without Rs: unknown
        self.assertEqual(P.match_cost("Bus Bays | 72104550", "cr"), [])   # crore header, rupee-sized figure: unknown

    def test_pdf_lakh_header_not_read_as_crore(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "main.pdf"
            cost_pdf(p, ["Item Amount (in Lakhs)", "1 Bus Bays 72.10"])
            c, _ = extract(p, "MAIN_REPORT")
        self.assertEqual([(f["value"], f["unit"]) for f in db.facts_for(c, "cost_component")], [("72.10", "INR lakh")])

    def test_counts_skip_years(self):
        hit = lambda s: sorted(v for e, a, v, _, _ in P.match_line(s) if a in ("cvpd", "aadt_veh", "aadt_pcu"))
        self.assertEqual(hit("CVPD (2024) 1910"), [1910])
        self.assertEqual(hit("Commercial vehicles (CVPD) in 2024: 4512"), [4512])
        self.assertEqual(hit("CVPD | 2024 | 2030 | 2040"), [])
        self.assertEqual(hit("AADT (2024) 8412"), [8412])
        self.assertEqual(hit("AADT | 2024 | 2030 | 2040"), [])
        self.assertEqual(hit("PCU | 2024 | 2030 | 2040"), [])
        self.assertEqual(hit("PCU in 2024: 12,840"), [12840])
        self.assertEqual(hit("2024 PCU/day"), [])

    def test_total_row_ends_cost_block(self):
        ctx = None
        for line in ("Item Amount (Rs. Cr.)", "Bus Bays 0.72", "Total 512.40", "Proposed Facilities"):
            ctx = P.money_context(line, ctx)
        self.assertIsNone(ctx)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "main.pdf"
            cost_pdf(p, ["Item Amount (Rs. Cr.)", "Bus Bays 0.72", "Total 512.40", "Proposed Facilities", "2 Bus Bays 4"])
            c, _ = extract(p, "MAIN_REPORT")
        self.assertEqual([f["value"] for f in db.facts_for(c, "cost_component")], ["0.72"])

    def test_maintenance_is_not_a_component(self):
        for s in ("Maintenance of service road Rs 2 Cr", "O&M of highway lighting Rs 1.2 Cr",
                  "Routine maintenance of drains 0.8 Cr", "Periodic renewal of main carriageway Rs 14 Cr"):
            self.assertEqual(P.match_cost(s, "cr"), [], s)


class CostFalseAlarmsRound4(unittest.TestCase):
    def test_rate_header_is_not_an_amount_header(self):
        for head in ("Component | Unit Cost (Rs. Cr/km)", "Item | Cost per km (Rs. Cr.)", "Item Cost per km (Rs. Cr.)",
                     "Description | Rate (Rs. Lakh)", "Item Rate (Rs. Lakh)"):
            self.assertIsNone(P.header_unit(head), head)
            self.assertIsNone(P.money_context(head, "cr"), head)        # also ends an amount table above it
            ctx = P.money_context(head, None)
            self.assertEqual(P.match_cost("Main Carriageway | 8.50", ctx), [], head)

    def test_rate_table_in_pptx_gives_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "deck.pptx"
            deck(p, table([["Component", "Unit Cost (Rs. Cr/km)"], ["Main Carriageway", "8.50"], ["Bus Bays", "0.40"]]))
            c, _ = extract(p, "PATSC_PPT")
        self.assertEqual(db.facts_for(c, "cost_component"), [])

    def test_unit_in_row_label(self):
        unit = lambda s, ctx: [(x[2], x[3]) for x in P.match_cost(s, ctx)]
        self.assertEqual(unit("Bus Bays (Rs in Lakhs) | 72.10", "cr"), [("72.10", "INR lakh")])   # row overrides header
        self.assertEqual(unit("Bus Bays (Rs. Crore) | 0.72", "lakh"), [("0.72", "INR Cr")])
        self.assertEqual(unit("Bus Bays (Rs. Crore) | 0.72", None), [("0.72", "INR Cr")])       # no header needed
        self.assertEqual(unit("Bus Bays (Rs in Lakhs) | 0.72 Cr", "cr"), [])                   # row units disagree
        self.assertEqual(unit("Bus Bays (lakh / crore) | 0.72", "cr"), [])

    def test_measure_rows_are_not_amounts(self):
        for s in ("Length of service road (km) | 12.5", "Land Acquisition (ha) | 85.2", "Main Carriageway width | 7.0",
                  "Retaining wall (m) | 1450", "Culverts (Nos) | 42", "Area of grade separated structures (sqm) | 5232"):
            self.assertEqual(P.match_cost(s, "cr"), [], s)

    def test_cvpd_thresholds_and_code_numbers(self):
        hit = lambda s: sorted(v for e, a, v, _, _ in P.match_line(s) if a == "cvpd")
        self.assertEqual(hit("Homogeneous section 1 CVPD | 1910"), [1910])
        self.assertEqual(hit("IRC SP 84 CVPD 2000"), [])
        self.assertEqual(hit("IRC:SP:117 CVPD"), [])
        self.assertEqual(hit("CVPD > 10,000"), [])
        self.assertEqual(hit("where CVPD is more than 1500"), [])
        self.assertEqual(hit("lanes required when > 450 CVPD"), [])
        self.assertEqual(hit("section 101 CVPD"), [])
        self.assertEqual(hit("12 CVPD"), [])                            # below 100: not a count read value-first
        self.assertEqual(hit("231 CVPD"), [231])
        self.assertEqual(hit("CVPD - 233"), [233])
