"""Synthetic DPR fixture package (T-04): an invented project with planted defects.

    make_synth.py --out tests/fixtures/synth_v1 --clean-out tests/fixtures/synth_clean --seed 7

Writes two packages that mimic the layout of a real NHAI HAM schedule package (schedules A-D, TCS
schedule, TCS drawings, plan & profile sheets, GAD sheets, main report, pavement report, cost
estimate with formulas + cached values, curve report, alignment KMZ):
  synth_v1/     every defect in DEFECTS planted; planted.json lists them (with page / cell)
  synth_clean/  the same package with no defects; planted.json == []
Each package carries truth.json: what every document literally says (extractor ground truth).
MANIFEST.sha256 (next to the packages) lists every binary. All names and values are invented.
Output is byte-identical for a given seed (fixed metadata dates, fixed zip times).
"""
import argparse, copy, hashlib, io, json, math, random, re, textwrap, zipfile
from pathlib import Path

import openpyxl
import pymupdf

BANNED = "75" + "3"  # sample project number: must never appear in any text we write
PDF_DATE = "D:20261201090000+05'30'"
ZIP_DT = (2026, 12, 1, 9, 0, 0)
A4, A4L, A3L = pymupdf.paper_rect("a4"), pymupdf.paper_rect("a4-l"), pymupdf.paper_rect("a3-l")

PROJECT = ("Four-Laning of Demopur - Testnagar Section of NH-999X (Design Ch. 10+000 to Design Ch. 40+000) "
           "on Hybrid Annuity Mode in the State of Exampleland")
AUTH = "National Highways Authority of India"
CONSULTANT = "DEMO DESIGN CONSULTANTS (SYNTHETIC)"
START, END = 10000, 40000

FILES = {
    "A": ("01_schedule_A.pdf", "SCHEDULE_A"), "B": ("02_schedule_B.pdf", "SCHEDULE_B"),
    "C": ("03_schedule_C.pdf", "SCHEDULE_C"), "D": ("04_schedule_D.pdf", "SCHEDULE_D"),
    "TCSS": ("05_tcs_schedule.pdf", "TCS_SCHEDULE"), "TCSD": ("06_tcs_drawings.pdf", "TCS_DRAWINGS"),
    "PP": ("07_plan_profile.pdf", "PLAN_PROFILE"), "GAD": ("08_gad_structures.pdf", "GAD"),
    "MR": ("09_main_report.pdf", "MAIN_REPORT"), "PR": ("10_pavement_report.pdf", "PAVEMENT_REPORT"),
    "EST": ("11_cost_estimate.xlsx", "COST_ESTIMATE"), "CR": ("12_curve_report.xlsx", "CURVE_REPORT"),
    "KMZ": ("13_alignment.kmz", "ALIGNMENT_KMZ"),
}

# id, family, expected_rule, doc key, description, may also trigger
DEFECTS = [
    ("D01", "CHAINAGE", "C01", "MR", "Main report states project end Ch. 40+150 and length 30.150 km; all schedules say 40+000 / 30.000 km", []),
    ("D02", "CHAINAGE", "C02", "TCSS", "TCS schedule gap of 60 m between two consecutive rows", ["C05"]),
    ("D03", "CHAINAGE", "C02", "TCSS", "TCS schedule overlap of 50 m between two consecutive rows", ["C05"]),
    ("D04", "CHAINAGE", "C02", "TCSS", "TCS schedule row: stated length is 90 m more than To - From", ["C05"]),
    ("D05", "CHAINAGE", "C05", "B", "Sch B service road table: stated total exceeds the sum of the rows by 100 m", []),
    ("D06", "CHAINAGE", "C23", "B", "Sch B service road row written with From > To (reversed)", []),
    ("D07", "STRUCTURE", "C03", "EST", "Box culvert in Sch B at Ch. 26+150 missing from the estimate Culvert sheet", []),
    ("D08", "STRUCTURE", "C03", "EST", "Estimate Bridge sheet has a minor bridge at Ch. 35+050 that is not in Sch B", []),
    ("D09", "STRUCTURE", "C03", "PP", "PUP at Ch. 30+820 (Sch B) has no callout on the plan & profile sheet", []),
    ("D10", "STRUCTURE", "C04", "EST", "Minor bridge Ch. 21+640: estimate span 1 x 18.0 m vs Sch B 1 x 15.0 m", []),
    ("D11", "STRUCTURE", "C04", "EST", "Minor bridge Ch. 33+410: estimate deck width 24.0 m vs Sch B 24.5 m", []),
    ("D12", "STRUCTURE", "C04", "PP", "Box culvert Ch. 13+050: P&P callout SPAN 1X3m vs Sch B 2 x 3.0 m", []),
    ("D13", "STRUCTURE", "C24", "B", "Sch B box culvert table lists Ch. 18+400 and again Ch. 18+420 (duplicate within 50 m)", ["C03"]),
    ("D14", "STRUCTURE", "C38", "B", "Box culvert Ch. 22+700 is 2 x 3.5 m (7.0 m > 6 m) but classed as a culvert, consistently in all documents", []),
    ("D15", "STRUCTURE", "C03", "MR", "Main report structure summary says 4 minor bridges; Sch B lists 3", []),
    ("D16", "DIMENSION", "C14", "B", "VUP Ch. 27+900 minimum vertical clearance 5.0 m < 5.5 m (SP:84 2.10.2), consistently in Sch B and GAD", []),
    ("D17", "DIMENSION", "C14", "B", "LVUP Ch. 36+240 clear span 1 x 10.5 m < 12 m horizontal clearance (SP:84 2.10.2), consistently in all documents", []),
    ("D18", "COMPLIANCE", "C17", "A", "Sch A Annex-II proposed ROW 45 m for Ch. 22+000-24+000, below 60 m and not listed in Sch D deviations", ["C08"]),
    ("D19", "COMPLIANCE", "C15", "TCSD", "TCS-2 drawing paved shoulder 1.5 m < 2.5 m (SP:84 Table 2.3); Sch B/D say 2.5 m", ["C08"]),
    ("D20", "GAD", "C04", "GAD", "GAD of major bridge Ch. 14+250 shows 3 x 32.0 m (dimension chain agrees); Sch B 3 x 30.0 m", []),
    ("D21", "GAD", "C04", "GAD", "GAD of minor bridge Ch. 12+180 shows overall deck width 24.0 m; Sch B 24.5 m", []),
    ("D22", "GAD", "C04", "GAD", "GAD of LVUP Ch. 19+060 shows vertical clearance 4.5 m; Sch B 4.0 m", []),
    ("D23", "GAD", "C03", "GAD", "SVUP Ch. 24+380 in Sch B has no GAD sheet", []),
    ("D24", "GAD", "C03", "GAD", "GAD sheet for a minor bridge at Ch. 28+450 that is not in Sch B", []),
    ("D25", "GEOMETRY", "C09", "CR", "Horizontal curve Ch. 23+300 radius 230 m < 250 m absolute minimum and not in Sch D Table D1", ["C35"]),
    ("D26", "GEOMETRY", "C10", "CR", "Curve Ch. 31+100: curve report design speed 100 km/h but Sch D Table D1 restricts it to 80 km/h", ["C09"]),
    ("D27", "GEOMETRY", "C11", "CR", "Curve Ch. 28+800 superelevation 8.0% > 7% maximum", []),
    ("D28", "GEOMETRY", "C12", "CR", "Vertical grade 3.60% between PVI Ch. 22+000 and 24+000 > 3.3% limiting gradient", []),
    ("D29", "BOQ", "C06", "EST", "Abs-MCW Bituminous Concrete amount is a hard-coded constant (6% above qty x rate)", []),
    ("D30", "BOQ", "C06", "EST", "RECAP check cell holds a #REF! formula (deleted reference) with cached #REF!", []),
    ("D31", "BOQ", "C06", "EST", "Grade Separator sheet sub-total SUM range omits the last structure row", ["C03"]),
    ("D32", "BOQ", "C24", "EST", "Abs-MCW tack coat item listed twice (same description, quantity and rate)", []),
    ("D33", "CROSS-PARAM", "C08", "MR", "Main report design speed 80 km/h; Sch D and drawings say 100 km/h", []),
    ("D34", "CROSS-PARAM", "C07", "MR", "Main report Total Project Cost differs from the estimate RECAP TPC by Rs 12.50 Cr", []),
    ("D35", "CROSS-PARAM", "C19", "EST", "Sch C lists 2 bus bays; estimate Abs-Bus Bay provides 1", []),
    ("D36", "CROSS-PARAM", "C20", "EST", "Sch B lists 5 junctions; estimate Abs-Junction provides 4", []),
    ("D37", "CROSS-PARAM", "C25", "PR", "Pavement report designs for 30 msa; main report and Sch B state 50 msa", []),
    ("D38", "COMPLIANCE", "C26", "PR", "Pavement report adopts design subgrade CBR 18% > 15% cap (MoRTH circular)", []),
    ("D39", "EDITION", "C18", "D", "Sch D cites IRC:SP:84-2014 (superseded by the 2019 edition)", []),
    ("D40", "EDITION", "C18", "D", "Sch D cites IRC:SP:73-2018 (two-lane manual) for a four-lane project", []),
    ("D41", "COMPLETENESS", "C29", "MR", "Main report mentions a foreign highway NH-998Y / Sampleganj town (copy-paste)", []),
    ("D42", "COMPLETENESS", "C40", "TCSD", "TCS drawings carry REV R0 dated 15-03-2025; every other document is R2 dated 01-12-2026", []),
    ("D43", "COVERAGE", "C41", "MR", "Main report has one raster-only page (scanned annexure, no text layer)", []),
    ("D44", "KMZ", "C33", "KMZ", "KMZ centreline ends 400 m short (29.600 km vs 30.000 km in Sch A/B)", []),
]

NAMES = {"MJB": "Major Bridge", "MNB": "Minor Bridge", "VUP": "Vehicular Underpass", "LVUP": "Light Vehicular Underpass",
         "SVUP": "Small Vehicular Underpass", "PUP": "Pedestrian Underpass", "BOX": "Box Culvert", "PIPE": "Pipe Culvert"}
GS = ("VUP", "LVUP", "SVUP", "PUP")
TCS_TYPES = {  # widths in m (per side for carriageway / shoulders / service road)
    "TCS-1": dict(desc="Four-Lane Divided Carriageway with Raised Median, Embankment up to 3.0 m",
                  carriageway=7.0, paved_shoulder=2.5, earthen_shoulder=1.5, median=5.0, service_road=0.0, row=60.0),
    "TCS-2": dict(desc="Four-Lane Divided Carriageway with Raised Median, Embankment above 3.0 m",
                  carriageway=7.0, paved_shoulder=2.5, earthen_shoulder=1.5, median=5.0, service_road=0.0, row=60.0),
    "TCS-3": dict(desc="Four-Lane Built-up Section with 7.0 m Service Roads on Both Sides",
                  carriageway=7.0, paved_shoulder=2.5, earthen_shoulder=0.0, median=5.0, service_road=7.0, row=60.0),
    "TCS-4": dict(desc="Approach to Grade Separated Structure with RS Wall and 7.0 m Slip Roads on Both Sides",
                  carriageway=7.0, paved_shoulder=2.5, earthen_shoulder=0.0, median=5.0, service_road=7.0, row=60.0),
}
CRUST = [("Bituminous Concrete (BC)", 40), ("Dense Bituminous Macadam (DBM)", 100), ("Wet Mix Macadam (WMM)", 250),
         ("Granular Sub-Base (GSB)", 200), ("Subgrade", 500)]
CODES = [("IRC:SP:84-2019", "Manual of Specifications and Standards for Four Laning of Highways"),
         ("IRC:37-2018", "Guidelines for the Design of Flexible Pavements"),
         ("IRC:5-2015", "Standard Specifications and Code of Practice for Road Bridges, Section I"),
         ("IRC:67-2022", "Code of Practice for Road Signs"),
         ("IRC:35-2015", "Code of Practice for Road Markings"),
         ("MoRTH Specifications for Road and Bridge Works (5th Revision)", "Specifications for road and bridge works")]


def ch(m):
    m = int(round(m))
    return f"{m // 1000}+{m % 1000:03d}"


def chf(m):
    km = int(m // 1000)
    return f"{km}+{m - km * 1000:06.2f}"


def clean_text(s):
    s = str(s)
    if BANNED in s:
        raise ValueError(f"banned marker in generated text: {s!r}")
    return s


# ----------------------------------------------------------------------------------------- world
def base_world(rng):
    S = []
    def st(t, c, n, span, width=24.5, vc=None, skew=0, height=None):
        S.append(dict(type=t, ch=c, n=n, span=span, width=width, vc=vc, skew=skew, height=height))
    st("MJB", 14250, 3, 30.0); st("MNB", 12180, 2, 10.0, skew=10); st("MNB", 21640, 1, 15.0); st("MNB", 33410, 3, 8.0, skew=15)
    st("VUP", 16520, 1, 20.0, vc=5.5); st("VUP", 27900, 1, 20.0, vc=5.5, skew=5)
    st("LVUP", 19060, 1, 12.0, vc=4.0); st("LVUP", 36240, 1, 12.0, vc=4.0); st("SVUP", 24380, 1, 7.0, vc=4.0)
    st("PUP", 30820, 1, 7.0, vc=3.0)
    for c, n, sp, h in [(11300, 1, 3.0, 3.0), (13050, 2, 3.0, 2.5), (18400, 1, 2.0, 2.0), (22700, 1, 4.0, 3.0),
                        (26150, 1, 3.0, 2.5), (29650, 1, 2.0, 2.0), (31950, 2, 2.0, 2.0), (35500, 1, 3.0, 3.0),
                        (37150, 1, 2.0, 2.0), (39200, 1, 2.0, 2.0)]:
        st("BOX", c, n, sp, height=h)
    for c, n in [(15600, 1), (20900, 1), (23900, 2), (28300, 1), (34600, 1), (38400, 2)]:
        st("PIPE", c, n, 1.2)
    S.sort(key=lambda s: s["ch"])

    curves = []  # start, arc length, radius, +1 left / -1 right, speed
    for s, L, R, d in [(10800, 300, 1200, 1), (12600, 260, 800, -1), (13900, 350, 2000, 1), (15800, 280, 600, -1),
                       (17900, 300, 1500, 1), (20800, 240, 900, -1), (23300, 220, 450, 1), (25600, 300, 1000, -1),
                       (28800, 260, 700, 1), (31100, 320, 360, -1), (33900, 250, 1800, 1), (36800, 300, 650, -1),
                       (38700, 280, 1100, 1)]:
        curves.append(dict(start=s, length=L, R=R, dir=d, speed=80 if R < 400 else 100))
    grades = [0.8, -0.6, 1.2, -1.0, 0.5, -0.4, 1.5, -1.2, 0.9, -0.7, 0.6, -0.9, 1.1, -0.5, 0.4]  # %, PVIs every 2 km

    specials = [(13850, 14650, "TCS-2"), (16270, 16770, "TCS-4"), (18810, 19310, "TCS-4"), (20000, 21000, "TCS-3"),
                (24130, 24630, "TCS-4"), (27650, 28150, "TCS-4"), (33210, 33610, "TCS-2"), (34500, 35200, "TCS-3"),
                (35990, 36490, "TCS-4")]
    tcs, pos = [], START
    for a, b, t in specials + [(END, END, None)]:
        while a - pos > 1600:
            piece = rng.randrange(600, 1500, 10)
            tcs.append([pos, pos + piece, rng.choice(["TCS-1", "TCS-1", "TCS-2"])]); pos += piece
        if a > pos:
            tcs.append([pos, a, "TCS-1"])
        if t:
            tcs.append([a, b, t])
        pos = max(pos, b)
    merged = []
    for r in tcs:
        if merged and merged[-1][2] == r[2]:
            merged[-1][1] = r[1]
        else:
            merged.append(r)
    return dict(structures=S, curves=curves, grades=grades, tcs=merged,
                junctions=[(11850, "Cross Junction", "VR", "VR"), (17300, "T-Junction", "MDR", "-"),
                           (23500, "Cross Junction", "SH", "SH"), (28640, "Y-Junction", "VR", "-"),
                           (34900, "T-Junction", "-", "ODR")],
                bus_bays=[(12900, "LHS"), (25300, "RHS")], truck_laybyes=[(31400, "LHS")], toll_plazas=[(30200, 8)],
                row=[[10000, 15000, 30.0, 60.0], [15000, 22000, 24.0, 60.0], [22000, 24000, 24.0, 60.0],
                     [24000, 32000, 30.0, 60.0], [32000, 40000, 24.0, 60.0]],
                design_speed=100, msa=50, cbr=8.0, aadt=[("CS-1", 15200, 18450, 26800), ("CS-2", 31000, 16900, 24300)])


def superelevation(R, V):
    cap = 5.0 if R > 400 else 7.0  # SP:84 2.9.3
    return round(min(cap, max(2.5, 100.0 * V * V / (225.0 * R))), 1)  # IRC:73 e = V^2/225R, in %


def transition(R, V):
    return max(30, 5 * math.ceil(2.7 * V * V / R / 5))


def struct_key(s):
    return f"{s['type']}@{s['ch']}"


def span_text(s, sep=" x "):
    return f"{s['n']}{sep}{s['span']:.1f}"


# ----------------------------------------------------------------------------------------- PDF helpers
class Pdf:
    def __init__(self, rect=A4, header=True, title=""):
        self.doc, self.rect, self.header, self.title = pymupdf.open(), rect, header, title
        self.page, self.y, self.m = None, 0, 40

    @property
    def pno(self):
        return self.doc.page_count

    def t(self, x, y, s, size=9, bold=False, rotate=0):
        self.page.insert_text((x, y), clean_text(s), fontsize=size, fontname="hebo" if bold else "helv", rotate=rotate)

    def new_page(self):
        self.page = self.doc.new_page(width=self.rect.width, height=self.rect.height)
        y = self.m
        if self.header:
            self.t(self.m, y, AUTH, 8, True); y += 10
            for line in textwrap.wrap(PROJECT, int((self.rect.width - 2 * self.m - 30) / 3.9)):
                self.t(self.m, y, line, 7.5); y += 9
            self.t(self.rect.width - self.m - 15, self.m, str(self.pno), 8)
            self.page.draw_line((self.m, y - 4), (self.rect.width - self.m, y - 4), width=0.5)
            y += 8
        if self.header:
            self.t(self.m, self.rect.height - 18, "SYNTHETIC TEST DOCUMENT - invented project and values, not a real DPR", 6)
        self.y = y
        return self.page

    def ensure(self, h):
        if self.page is None or self.y + h > self.rect.height - 45:
            self.new_page()

    def para(self, s, size=9.5, bold=False, indent=0):
        for line in textwrap.wrap(s, int((self.rect.width - 2 * self.m - indent) / (size * 0.5))) or [""]:
            self.ensure(size + 4)
            self.t(self.m + indent, self.y + size, line, size, bold)
            self.y += size + 3
        self.y += 4

    def heading(self, s, size=11):
        self.ensure(60)
        self.y += 4
        self.para(s, size, True)

    def table(self, headers, rows, widths, size=8, break_after=None, contd=None):
        """Ruled table (rects per cell); header repeated after a page break. Returns the page of each row."""
        W = self.rect.width - 2 * self.m
        xs = [self.m]
        for w in widths:
            xs.append(xs[-1] + W * w / sum(widths))

        def lines(cells):
            out = []
            for i, c in enumerate(cells):
                n = max(3, int((xs[i + 1] - xs[i] - 5) / (size * 0.55)))
                out.append([w for part in str("" if c is None else c).split("\n") for w in (textwrap.wrap(part, n) or [""])])
            return out

        def height(cells):
            return max(len(c) for c in lines(cells)) * (size + 2) + 5

        def draw(cells, bold):
            h = height(cells)
            for i, ls in enumerate(lines(cells)):
                r = pymupdf.Rect(xs[i], self.y, xs[i + 1], self.y + h)
                self.page.draw_rect(r, color=(0, 0, 0), width=0.6)
                for k, line in enumerate(ls):
                    self.t(r.x0 + 2.5, r.y0 + size + 2 + k * (size + 2), line, size, bold)
            self.y += h

        self.ensure(height(headers) + (height(rows[0]) if rows else 0))
        draw(headers, True)
        pages = []
        for i, row in enumerate(rows):
            if (break_after and i == break_after) or self.y + height(row) > self.rect.height - 45:
                self.new_page()
                if contd:
                    self.para(contd, 9, True)
                draw(headers, True)
            draw(row, False)
            pages.append(self.pno)
        self.y += 10
        return pages

    def save(self, path):
        self.doc.set_metadata({"title": self.title, "author": "Synthetic Generator", "subject": "SAMANVAY test fixture",
                               "keywords": "", "creator": "make_synth.py", "producer": "PyMuPDF",
                               "creationDate": PDF_DATE, "modDate": PDF_DATE})
        Path(path).write_bytes(self.doc.tobytes(garbage=4, deflate=True, no_new_id=True))
        self.doc.close()


def title_block(pdf, title, subtitle, dwg_no, rev, date):
    p, W, H = pdf.page, pdf.rect.width, pdf.rect.height
    p.draw_rect(pymupdf.Rect(20, 20, W - 20, H - 20), width=1.2)
    x0, y0 = W - 440, H - 160
    p.draw_rect(pymupdf.Rect(x0, y0, W - 20, H - 20), width=1)
    for yy in (y0 + 40, y0 + 80, y0 + 110):
        p.draw_line((x0, yy), (W - 20, yy), width=0.6)
    p.draw_line((x0 + 210, y0 + 80), (x0 + 210, H - 20), width=0.6)
    t = pdf.t
    t(x0 + 5, y0 + 11, "CLIENT:", 6); t(x0 + 50, y0 + 12, AUTH.upper(), 8, True)
    t(x0 + 5, y0 + 23, "DPR CONSULTANT:", 6); t(x0 + 80, y0 + 24, CONSULTANT, 7)
    t(x0 + 5, y0 + 35, "SCALE: N.T.S", 6)
    t(x0 + 5, y0 + 51, "PROJECT:", 6)
    for k, line in enumerate(textwrap.wrap(PROJECT, 88)):
        t(x0 + 45, y0 + 51 + k * 9, line, 6.5)
    t(x0 + 5, y0 + 93, "TITLE:", 6); t(x0 + 35, y0 + 94, title, 9, True)
    t(x0 + 5, y0 + 105, subtitle, 6.5)
    t(x0 + 5, y0 + 122, "DRAWING NO.", 6); t(x0 + 5, y0 + 134, dwg_no, 7.5)
    t(x0 + 215, y0 + 92, f"REV:  {rev}", 7); t(x0 + 300, y0 + 92, "SIZE:  A3", 7)
    t(x0 + 215, y0 + 104, f"DATE: {date}", 7)
    t(x0 + 215, y0 + 119, "DESIGNED BY  DD", 6); t(x0 + 215, y0 + 128, "DRAWN BY  SG", 6); t(x0 + 215, y0 + 137, "CHECKED BY  QA", 6)
    t(40, H - 26, "SYNTHETIC TEST DOCUMENT - invented project and values", 6)


# ----------------------------------------------------------------------------------------- generator
class Gen:
    def __init__(self, out, seed, defects):
        self.out, self.seed, self.D = Path(out), seed, set(defects)
        self.w = base_world(random.Random(seed))
        self.loc = {}
        self.truth = {"package": self.out.name, "seed": seed, "files": {v[0]: v[1] for v in FILES.values()}, "docs": {}}
        self.rev, self.date = "R2", "01-12-2026"
        self.views()

    def on(self, d):
        return d in self.D

    def at(self, d, **kw):
        if self.on(d):
            self.loc[d] = {k: v for k, v in kw.items() if v is not None}

    def doc(self, key):
        return self.truth["docs"].setdefault(FILES[key][0], {"role": FILES[key][1]})

    # per-document views of the structure list (defects mutate a view, not the world)
    def views(self):
        S = self.w["structures"]
        if self.on("D14"):
            s = self.find(S, 22700); s.update(n=2, span=3.5)
        if self.on("D16"):
            self.find(S, 27900)["vc"] = 5.0
        if self.on("D17"):
            self.find(S, 36240)["span"] = 10.5
        self.v = {k: copy.deepcopy(S) for k in ("B", "EST", "PP", "GAD")}
        if self.on("D13"):
            dup = dict(self.find(self.v["B"], 18400), ch=18420); self.v["B"].append(dup)
        if self.on("D07"):
            self.v["EST"].remove(self.find(self.v["EST"], 26150))
        if self.on("D08"):
            self.v["EST"].append(dict(type="MNB", ch=35050, n=2, span=8.0, width=24.5, vc=None, skew=0, height=None))
        if self.on("D10"):
            self.find(self.v["EST"], 21640)["span"] = 18.0
        if self.on("D11"):
            self.find(self.v["EST"], 33410)["width"] = 24.0
        if self.on("D09"):
            self.v["PP"].remove(self.find(self.v["PP"], 30820))
        if self.on("D12"):
            self.find(self.v["PP"], 13050)["n"] = 1
        self.v["GAD"] = [s for s in self.v["GAD"] if s["type"] in ("MJB", "MNB") + GS]
        if self.on("D20"):
            self.find(self.v["GAD"], 14250)["span"] = 32.0
        if self.on("D21"):
            self.find(self.v["GAD"], 12180)["width"] = 24.0
        if self.on("D22"):
            self.find(self.v["GAD"], 19060)["vc"] = 4.5
        if self.on("D23"):
            self.v["GAD"].remove(self.find(self.v["GAD"], 24380))
        if self.on("D24"):
            self.v["GAD"].append(dict(type="MNB", ch=28450, n=2, span=12.0, width=24.5, vc=None, skew=0, height=None))
        for k in self.v:
            self.v[k].sort(key=lambda s: s["ch"])
        # curves / grades as stated by the curve report and P&P
        self.curves = copy.deepcopy(self.w["curves"])
        for c in self.curves:
            c["e"] = superelevation(c["R"], c["speed"]); c["Ls"] = transition(c["R"], c["speed"])
        self.restricted = [c for c in self.curves if c["speed"] < self.w["design_speed"]]  # Sch D Table D1 (clean)
        if self.on("D25"):
            c = self.cfind(23300); c["R"] = 230; c["e"] = superelevation(230, c["speed"])
        if self.on("D26"):
            self.cfind(31100)["speed"] = 100
        if self.on("D27"):
            self.cfind(28800)["e"] = 8.0
        self.grades = list(self.w["grades"])
        if self.on("D28"):
            self.grades[6] = 3.6
        for c in self.curves:
            c["delta"] = c["length"] / c["R"]
            c["hip"] = c["start"] + c["R"] * math.tan(c["delta"] / 2)

    @staticmethod
    def find(lst, c):
        return next(s for s in lst if s["ch"] == c)

    def cfind(self, start):
        return next(c for c in self.curves if c["start"] == start)

    def struct_truth(self, s, page=None):
        d = {"key": struct_key(s), "type": s["type"], "chainage_m": s["ch"], "chainage_text": ch(s["ch"]),
             "nspans": s["n"], "span_m": s["span"], "total_length_m": round(s["n"] * s["span"], 3), "width_m": s["width"],
             "vertical_clearance_m": s["vc"], "skew_deg": s["skew"], "height_m": s["height"]}
        if page:
            d["page"] = page
        return d

    def path(self, key):
        return self.out / FILES[key][0]

    # ------------------------------------------------------------------ Schedule A
    def sch_a(self):
        w, pdf, T = self.w, Pdf(title="Schedule A"), self.doc("A")
        pdf.new_page()
        pdf.heading("SCHEDULE - A", 14); pdf.para("(See Clause 10.1)"); pdf.heading("SITE OF THE PROJECT")
        pdf.para("1. The Site")
        pdf.para("1.1 Site of the Project Highway shall include the land, buildings, structures and road works as "
                 "described in Annex-I of this Schedule-A.", indent=10)
        pdf.para("1.2 The Right of Way to be provided to the Concessionaire is specified in Annex-II of this Schedule-A.", indent=10)
        pdf.para("1.3 Existing chainage coincides with design chainage for this project.", indent=10)
        pdf.new_page()
        pdf.heading("Annex - I (Schedule-A)"); pdf.heading("Site for Project")
        pdf.para(f"A. Project Highway. The project highway starts at Design Ch. {ch(START)} and ends at Design Ch. {ch(END)}; "
                 f"total length {(END - START) / 1000:.3f} km. The existing highway is a two-lane carriageway with paved shoulders.")
        stretches = [(10000, 20000, "Demopur/Exampleland", "Two-Lane + PS"), (20000, 21000, "Demopur/Exampleland", "Two-Lane (Built-up)"),
                     (21000, 30000, "Demopur/Exampleland", "Two-Lane + PS"), (30000, 34500, "Testnagar/Exampleland", "Two-Lane + PS"),
                     (34500, 40000, "Testnagar/Exampleland", "Two-Lane + PS")]
        rows = [[ch(a), ch(b), f"{(b - a) / 1000:.3f}", d, l] for a, b, d, l in stretches] + [["Total Length (km)", "", f"{(END - START) / 1000:.3f}", "", ""]]
        pg = pdf.table(["Chainage\nFrom", "Chainage\nTo", "Length\n(km)", "District/State", "Existing Lane\nConfiguration"], rows, [1, 1, 0.8, 1.6, 1.6])
        T["limits"] = {"start_m": START, "end_m": END, "length_km": (END - START) / 1000}
        T["stretches"] = [{"from_m": a, "to_m": b, "district": d, "lanes": l, "page": pg[i]} for i, (a, b, d, l) in enumerate(stretches)]
        pdf.heading("B. Existing Junctions")
        rows = [[i + 1, ch(c), l, r, t, "At Grade"] for i, (c, t, l, r) in enumerate(w["junctions"])]
        pg = pdf.table(["Sr.\nNo.", "Existing\nChainage (Km)", "Category of\nRoad on LHS", "Category of\nRoad on RHS", "Junction\nType", "Remarks"], rows, [0.5, 1, 1, 1, 1.2, 1])
        T["junctions"] = [{"chainage_m": c, "type": t, "page": pg[i]} for i, (c, t, l, r) in enumerate(w["junctions"])]
        pdf.heading("C. Existing Structures")
        ex = [s for s in w["structures"] if s["type"] in ("MJB", "MNB", "BOX", "PIPE")]
        rows = []
        for i, s in enumerate(ex):
            e_span = f"{s['n'] + 1} x {max(1.0, round(s['span'] * 0.6, 1)):.1f}" if s["type"] in ("MJB", "MNB") else ("1 x 0.9 dia" if s["type"] == "PIPE" else "1 x 1.5")
            rows.append([i + 1, ch(s["ch"]), "Bridge" if s["type"] in ("MJB", "MNB") else ("Pipe Culvert" if s["type"] == "PIPE" else "Slab Culvert"), e_span, "Reconstruction"])
        pg = pdf.table(["Sr.\nNo.", "Existing\nChainage (Km)", "Type of\nStructure", "Existing Span\n(Nos. x Span (m))", "Proposal"], rows, [0.5, 1, 1.2, 1.4, 1.2])
        T["existing_structures"] = [{"chainage_m": s["ch"], "type": r[2], "span_text": r[3], "proposal": r[4], "page": pg[i]} for i, (s, r) in enumerate(zip(ex, rows))]
        pdf.new_page()
        pdf.heading("Annex - II (Schedule-A)"); pdf.heading("Right of Way")
        pdf.para("The proposed Right of Way (PROW) to be handed over to the Concessionaire is given below.")
        row = copy.deepcopy(w["row"])
        if self.on("D18"):
            row[2][3] = 45.0
        rows = [[i + 1, ch(a), ch(b), f"{(b - a) / 1000:.3f}", f"{e:.1f}", f"{p:.1f}", "Additional land to be acquired"] for i, (a, b, e, p) in enumerate(row)]
        pg = pdf.table(["Sr.\nNo.", "Design Ch.\nFrom (Km)", "Design Ch.\nTo (Km)", "Length\n(km)", "Existing\nROW (m)", "Proposed\nROW (m)", "Remarks"], rows, [0.5, 1, 1, 0.8, 0.8, 0.8, 1.6])
        T["row"] = [{"from_m": a, "to_m": b, "existing_row_m": e, "proposed_row_m": p, "page": pg[i]} for i, (a, b, e, p) in enumerate(row)]
        self.at("D18", page=pg[2], text=f"{ch(22000)} {ch(24000)} 45.0")
        pdf.new_page()
        pdf.heading("Annex - III (Schedule-A)"); pdf.para("Alignment plans: as per the plan and profile drawings of the project highway.")
        T["pages"] = pdf.pno
        pdf.save(self.path("A"))

    # ------------------------------------------------------------------ Schedule B
    def sch_b(self):
        w, pdf, T, S = self.w, Pdf(title="Schedule B"), self.doc("B"), self.v["B"]
        pdf.new_page()
        pdf.heading("SCHEDULE - B", 14); pdf.para("(See Clause 2.1)"); pdf.heading("DEVELOPMENT OF THE PROJECT")
        pdf.para("1. Development of the Project shall include construction of the Project Highway as described in this Schedule-B and Schedule-C.")
        pdf.para("2. The Project Highway shall be designed and constructed in conformity with the Specifications and Standards in Schedule-D.")
        pdf.new_page()
        pdf.heading("Annexure - I (Schedule - B)"); pdf.heading("Description of Four-Lane Project Highway")
        pdf.para(f"1.1 The project highway from Design Ch. {ch(START)} to Design Ch. {ch(END)} (length {(END - START) / 1000:.3f} km) shall be "
                 "four-laned with a divided carriageway of 2 x 7.0 m (lane width 3.5 m), paved shoulders of 2.5 m, earthen shoulders of 1.5 m "
                 "and a raised median of 5.0 m, as per the typical cross sections.")
        pdf.para("1.2 The proposed Right of Way shall be as specified in Annex-II of Schedule-A (60 m unless stated otherwise).")
        T["params"] = {"start_m": START, "end_m": END, "length_km": 30.0, "carriageway_m": 7.0, "lane_width_m": 3.5,
                       "paved_shoulder_m": 2.5, "earthen_shoulder_m": 1.5, "median_m": 5.0, "row_m": 60.0, "design_msa": w["msa"]}
        # 2.8 service roads (from TCS-3 / TCS-4 rows)
        pdf.heading("2.8 Service Roads / Slip Roads")
        sr = [r for r in w["tcs"] if TCS_TYPES[r[2]]["service_road"] > 0]
        rows, srt = [], []
        for i, (a, b, t) in enumerate(sr):
            L = b - a
            fa, fb = (b, a) if (self.on("D06") and i == 2) else (a, b)
            rows.append([i + 1, ch(fa), ch(fb), L, L, "7.00", 2 * L, t])
            srt.append({"from_m": fa, "to_m": fb, "lhs_m": L, "rhs_m": L, "width_m": 7.0, "total_m": 2 * L, "tcs": t})
        total = sum(2 * (b - a) for a, b, t in sr) + (100 if self.on("D05") else 0)
        rows.append(["Total", "", "", "", "", "", total, ""])
        pg = pdf.table(["Sr.\nNo.", "Design Ch.\nFrom (Km)", "Design Ch.\nTo (Km)", "Length (m)\nLHS", "Length (m)\nRHS",
                        "Paved Carriageway\nWidth (m)", "Total (m)", "Remarks"], rows, [0.5, 1, 1, 0.8, 0.8, 1.1, 0.8, 0.8])
        for i, r in enumerate(srt):
            r["page"] = pg[i]
        T["service_roads"], T["service_road_total_m"] = srt, total
        self.at("D05", page=pg[-1], text=f"Total {total}")
        self.at("D06", page=pg[2], text=f"{ch(sr[2][1])} {ch(sr[2][0])}")
        # 2.9 grade separated structures
        T["structures"] = []
        for code, sec in (("VUP", "2.9.1 Vehicular Underpasses (VUP)"), ("LVUP", "2.9.2 Light Vehicular Underpasses (LVUP)"),
                          ("SVUP", "2.9.3 Small Vehicular Underpasses (SVUP)"), ("PUP", "2.9.4 Pedestrian Underpasses (PUP)")):
            lst = [s for s in S if s["type"] == code]
            pdf.heading(sec)
            rows = [[i + 1, ch(s["ch"]), f"1 x {s['span']:.1f}", f"{s['width']:.2f}", f"{s['vc']:.2f}", f"{s['skew']}°" if s["skew"] else "-", "New Construction"] for i, s in enumerate(lst)]
            pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "*Clear Span\nArrangement (m)", "Total\nWidth (m)", "Minimum Vertical\nClearance (m)", "Skew Angle\n(Degree)", "Remarks"], rows, [0.5, 1, 1.1, 0.8, 1.1, 0.8, 1.2])
            T["structures"] += [self.struct_truth(s, pg[i]) for i, s in enumerate(lst)]
            for i, s in enumerate(lst):
                if s["ch"] == 27900: self.at("D16", page=pg[i], text="5.00")
                if s["ch"] == 36240: self.at("D17", page=pg[i], text="1 x 10.5")
        pdf.para("Minimum vertical and horizontal clearances at underpasses shall be as per clause 2.10.2 of IRC:SP:84-2019.")
        pdf.heading("2.10 Typical Cross Section (TCS) of the Project Highway")
        rows = [[i + 1, ch(a), ch(b), b - a, t, TCS_TYPES[t]["desc"]] for i, (a, b, t) in enumerate(w["tcs"])]
        pg = pdf.table(["Sr.\nNo.", "Chainage (km)\nFrom", "Chainage (km)\nTo", "Length\n(m)", "TCS No.", "Description"], rows, [0.5, 1, 1, 0.7, 0.7, 3.5], size=7.5)
        T["tcs_rows"] = [{"from_m": a, "to_m": b, "length_m": b - a, "tcs": t, "page": pg[i]} for i, (a, b, t) in enumerate(w["tcs"])]
        pdf.heading("3. Intersections and Grade Separators"); pdf.heading("3.1 At-Grade Junctions")
        rows = [[i + 1, ch(c), t, l, r, "SH" if "SH" in (l, r) else ("MDR/ODR" if {"MDR", "ODR"} & {l, r} else "VR"), "Improvement as per IRC:SP:84-2019"] for i, (c, t, l, r) in enumerate(w["junctions"])]
        pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "Type", "Leads to\nLHS", "Leads to\nRHS", "Category of\nCrossroad", "Remarks"], rows, [0.5, 1, 1.1, 0.7, 0.7, 0.9, 1.8])
        T["junctions"] = [{"chainage_m": c, "type": t, "page": pg[i]} for i, (c, t, l, r) in enumerate(w["junctions"])]
        pdf.heading("5. Pavement Design")
        pdf.para(f"5.1 The main carriageway shall have flexible pavement designed for {w['msa']} msa for a design period of 20 years "
                 "as per IRC:37-2018 with an effective subgrade CBR of 8%.")
        pg = pdf.table(["Pavement Layer", "Minimum Crust Thickness (mm)"], [[a, b] for a, b in CRUST], [2, 1.2])
        T["crust_mm"] = {a: b for a, b in CRUST}
        # 7 structures
        pdf.new_page()
        pdf.heading("7. Structures"); pdf.para("7.1 All bridges, culverts and structures shall be designed for the loadings specified in IRC:6.")
        box = [s for s in S if s["type"] == "BOX"]
        pdf.heading("7.2 New Box Culverts")
        rows = [[i + 1, ch(s["ch"]), span_text(s), f"{s['height']:.1f}", f"{s['width']:.2f}", "Balancing", "New Construction"] for i, s in enumerate(box)]
        pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "Span Arrangement\n(Nos. x Span (m))", "Height\n(m)", "Total\nWidth (m)", "Culvert\nCrossing Type", "Remarks"],
                       rows, [0.5, 1, 1.3, 0.7, 0.8, 1, 1.2], break_after=5, contd="7.2 New Box Culverts (contd.)")
        T["structures"] += [self.struct_truth(s, pg[i]) for i, s in enumerate(box)]
        T["continued_table"] = {"title": "7.2 New Box Culverts", "pages": sorted(set(pg)), "rows": len(box)}
        for i, s in enumerate(box):
            if s["ch"] == 18420: self.at("D13", page=pg[i], text="18+400 and 18+420")
            if s["ch"] == 22700: self.at("D14", page=pg[i], text="2 x 3.5")
        pipes = [s for s in S if s["type"] == "PIPE"]
        pdf.heading("7.3 New Pipe Culverts")
        rows = [[i + 1, ch(s["ch"]), f"{s['n']} x {s['span']:.1f} dia", f"{s['width']:.2f}", "New Construction"] for i, s in enumerate(pipes)]
        pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "No. of Pipes x\nDia (m)", "Total\nWidth (m)", "Remarks"], rows, [0.5, 1, 1.3, 0.8, 1.4])
        T["structures"] += [self.struct_truth(s, pg[i]) for i, s in enumerate(pipes)]
        for code, sec in (("MJB", "7.4 Major Bridges"), ("MNB", "7.5 Minor Bridges")):
            lst = [s for s in S if s["type"] == code]
            pdf.heading(sec)
            rows = [[i + 1, ch(s["ch"]), span_text(s), f"{s['n'] * s['span']:.1f}", f"{s['width']:.2f}", f"{s['skew']}°" if s["skew"] else "-", "Reconstruction"] for i, s in enumerate(lst)]
            pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "Proposed Span\nArrangement\n(Nos. x Span (m))", "Total\nLength (m)", "Total\nWidth (m)", "Skew\nAngle", "Remarks"], rows, [0.5, 1, 1.3, 0.8, 0.8, 0.7, 1.1])
            T["structures"] += [self.struct_truth(s, pg[i]) for i, s in enumerate(lst)]
        T["structures"].sort(key=lambda d: (d["chainage_m"], d["type"]))
        T["pages"] = pdf.pno
        pdf.save(self.path("B"))

    # ------------------------------------------------------------------ Schedule C
    def sch_c(self):
        w, pdf, T = self.w, Pdf(title="Schedule C"), self.doc("C")
        pdf.new_page()
        pdf.heading("SCHEDULE - C", 14); pdf.para("(See Clause 2.1)"); pdf.heading("PROJECT FACILITIES")
        pdf.para("1. The Concessionaire shall construct the Project Facilities described in this Schedule-C.")
        pdf.heading("2.1 Bus Bays and Passenger Shelters")
        pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "Side", "Remarks"], [[i + 1, ch(c), s, "Bus bay with shelter"] for i, (c, s) in enumerate(w["bus_bays"])], [0.5, 1.2, 0.8, 2])
        T["bus_bays"] = [{"chainage_m": c, "side": s, "page": pg[i]} for i, (c, s) in enumerate(w["bus_bays"])]
        pdf.heading("2.2 Truck Lay-byes")
        pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "Side", "Remarks"], [[i + 1, ch(c), s, "Truck lay-bye"] for i, (c, s) in enumerate(w["truck_laybyes"])], [0.5, 1.2, 0.8, 2])
        T["truck_laybyes"] = [{"chainage_m": c, "side": s, "page": pg[i]} for i, (c, s) in enumerate(w["truck_laybyes"])]
        pdf.heading("2.3 Toll Plaza")
        pg = pdf.table(["Sr.\nNo.", "Design\nChainage (Km)", "No. of Lanes", "Remarks"], [[i + 1, ch(c), n, "Toll plaza with ETC"] for i, (c, n) in enumerate(w["toll_plazas"])], [0.5, 1.2, 0.8, 2])
        T["toll_plazas"] = [{"chainage_m": c, "lanes": n, "page": pg[i]} for i, (c, n) in enumerate(w["toll_plazas"])]
        pdf.heading("2.4 Highway Lighting")
        lit = [(a, b) for a, b, t in w["tcs"] if t == "TCS-3"]
        pg = pdf.table(["Sr.\nNo.", "Design Ch.\nFrom (Km)", "Design Ch.\nTo (Km)", "Length (m)"], [[i + 1, ch(a), ch(b), b - a] for i, (a, b) in enumerate(lit)], [0.5, 1, 1, 1])
        T["lighting"] = [{"from_m": a, "to_m": b, "page": pg[i]} for i, (a, b) in enumerate(lit)]
        pdf.para("Road signs and markings shall be provided as per IRC:67-2022 and IRC:35-2015.")
        T["pages"] = pdf.pno
        pdf.save(self.path("C"))

    # ------------------------------------------------------------------ Schedule D
    def sch_d(self):
        w, pdf, T = self.w, Pdf(title="Schedule D"), self.doc("D")
        sp84 = "IRC:SP:84-2014" if self.on("D39") else "IRC:SP:84-2019"
        pdf.new_page()
        pdf.heading("SCHEDULE - D", 14); pdf.para("(See Clause 2.1)"); pdf.heading("SPECIFICATIONS AND STANDARDS")
        pdf.para(f"1. The Contractor shall comply with the Manual of Specifications and Standards for Four Laning of Highways ({sp84}) "
                 "and the codes listed in this Schedule, as modified by the deviations in Annex-I.")
        if self.on("D39"):
            self.at("D39", page=pdf.pno, text=sp84)
        pdf.heading("2. Design Parameters")
        params = [("Design Speed (Ruling)", "100 km/h"), ("Terrain", "Plain / Rolling"), ("Number of Lanes", "4 (divided)"),
                  ("Lane Width", "3.5 m"), ("Paved Shoulder", "2.5 m"), ("Earthen Shoulder", "1.5 m"), ("Raised Median", "5.0 m"),
                  ("Right of Way", "60 m"), ("Maximum Superelevation", "7.0 %"), ("Ruling Gradient", "2.5 %"),
                  ("Design Traffic", f"{w['msa']} msa"), ("Design Period (Pavement)", "20 years")]
        pg = pdf.table(["Parameter", "Value"], params, [2, 1.4])
        T["params"] = {"design_speed_kmph": 100, "terrain": "plain/rolling", "lanes": 4, "lane_width_m": 3.5, "paved_shoulder_m": 2.5,
                       "earthen_shoulder_m": 1.5, "median_m": 5.0, "row_m": 60.0, "max_superelevation_pct": 7.0,
                       "ruling_gradient_pct": 2.5, "design_msa": w["msa"], "design_period_years": 20, "page": pg[0]}
        pdf.heading("3. Codes and Standards")
        codes = [(sp84 if c.startswith("IRC:SP:84") else c, t) for c, t in CODES]
        if self.on("D40"):
            codes.insert(1, ("IRC:SP:73-2018", "Manual of Specifications and Standards for Two Laning of Highways"))
        pg = pdf.table(["Sr.\nNo.", "Code", "Title"], [[i + 1, c, t] for i, (c, t) in enumerate(codes)], [0.5, 1.8, 3.5])
        T["codes"] = [{"code": c, "page": pg[i]} for i, (c, t) in enumerate(codes)]
        if self.on("D40"):
            self.at("D40", page=pg[1], text="IRC:SP:73-2018")
        pdf.new_page()
        pdf.heading("Annex - I (Schedule - D): Deviations from the Manual")
        r = self.restricted[0]
        devs = [("2.9.4", "Radius of Horizontal Curve", f"Curve from Ch. {ch(r['start'])} to Ch. {ch(r['start'] + r['length'])} has radius {r['R']} m "
                 f"(below desirable minimum); speed restricted to {r['speed']} km/h as per Table D1."),
                ("2.6", "Shoulders", "Earthen shoulder omitted in built-up sections and grade-separated approaches (TCS-3, TCS-4)."),
                ("2.10", "Typical Cross Section", "Chainage-wise typical cross sections as specified in Schedule-B.")]
        pg = pdf.table(["Sr.\nNo.", "Clause No.", "Details of Item", "Description of Deviation"], [[i + 1, *d] for i, d in enumerate(devs)], [0.5, 0.8, 1.5, 4])
        T["deviations"] = [{"clause": d[0], "item": d[1], "page": pg[i]} for i, d in enumerate(devs)]
        pdf.heading("Table D1: Speed-Restricted Stretches")
        rows, d1 = [], []
        for i, c in enumerate(self.restricted):
            a, b = round(c["start"], -1), round(c["start"] + c["length"], -1)
            rows.append([i + 1, ch(a), ch(b), b - a, f"{c['speed']} km/h"])
            d1.append({"from_m": a, "to_m": b, "length_m": b - a, "speed_kmph": c["speed"], "radius_m": c["R"]})
        pg = pdf.table(["Sr. No.", "Chainage\nFrom (km)", "Chainage\nTo (km)", "Length (m)", "Speed (kmph)"], rows, [0.6, 1, 1, 1, 1])
        for i, r in enumerate(d1):
            r["page"] = pg[i]
        T["table_d1"] = d1
        T["pages"] = pdf.pno
        pdf.save(self.path("D"))

    # ------------------------------------------------------------------ TCS schedule (A4 landscape, 2 pages)
    def tcs_schedule(self):
        w, pdf, T = self.w, Pdf(A4L, title="TCS Schedule"), self.doc("TCSS")
        rows = [list(r) for r in w["tcs"]]
        lens = [b - a for a, b, t in rows]
        if self.on("D02"):  # gap: row 5 ends 60 m early
            rows[4][1] -= 60; lens[4] -= 60
        if self.on("D03"):  # overlap: row 12 starts 50 m early
            rows[11][0] -= 50; lens[11] += 50
        if self.on("D04"):  # stated length wrong (digit swap)
            lens[8] = rows[8][1] - rows[8][0] + 90
        pdf.new_page()
        pdf.heading("TYPICAL CROSS SECTION SCHEDULE", 13)
        out = [[i + 1, ch(a), ch(b), lens[i], t, TCS_TYPES[t]["desc"]] for i, (a, b, t) in enumerate(rows)]
        pg = pdf.table(["Sr. No.", "Chainage (km)\nFrom", "Chainage (km)\nTo", "Length (m)", "TCS No.", "Description"], out, [0.5, 0.9, 0.9, 0.7, 0.6, 4.2], size=8)
        T["rows"] = [{"sr": i + 1, "from_m": a, "to_m": b, "length_m": lens[i], "tcs": t, "page": pg[i]} for i, (a, b, t) in enumerate(rows)]
        self.at("D02", page=pg[5], text=f"{ch(rows[4][1])} / {ch(rows[5][0])}")
        self.at("D03", page=pg[11], text=f"{ch(rows[10][1])} / {ch(rows[11][0])}")
        self.at("D04", page=pg[8], text=f"{ch(rows[8][0])}-{ch(rows[8][1])} length {lens[8]}")
        pdf.heading("Summary")
        summ = {}
        for (a, b, t), L in zip(rows, lens):
            summ[t] = summ.get(t, 0) + L
        srows = [[t, TCS_TYPES[t]["desc"], summ[t]] for t in sorted(summ)] + [["Total", "", sum(lens)]]
        pg = pdf.table(["TCS No.", "Description", "Total Length (m)"], srows, [0.8, 4, 1.2])
        T["summary"] = {t: summ[t] for t in sorted(summ)}
        T["summary_total_m"] = sum(lens)
        T["types"] = TCS_TYPES
        T["pages"] = pdf.pno
        pdf.save(self.path("TCSS"))

    # ------------------------------------------------------------------ TCS drawings (A3)
    def tcs_drawings(self):
        pdf, T = Pdf(A3L, header=False, title="Typical Cross Sections"), self.doc("TCSD")
        rev, date = ("R0", "15-03-2025") if self.on("D42") else (self.rev, self.date)
        W, H = A3L.width, A3L.height
        pdf.new_page()
        title_block(pdf, "TYPICAL CROSS SECTION", "INDEX OF TYPICAL CROSS SECTIONS", "DX/NH-999X/TCS/00", rev, date)
        pdf.y = 60
        pdf.m = 60
        pdf.table(["TCS No.", "Description", "Drawing No."], [[t, d["desc"], f"DX/NH-999X/TCS/{i + 1:02d}"] for i, (t, d) in enumerate(TCS_TYPES.items())], [0.8, 4, 1.4], size=9)
        self.at("D42", page=1, text=f"REV: {rev} DATE: {date}")
        T["types"] = {}
        for i, (t, d) in enumerate(TCS_TYPES.items()):
            d = dict(d)
            if t == "TCS-2" and self.on("D19"):
                d["paved_shoulder"] = 1.5
            p = pdf.new_page()
            title_block(pdf, "TYPICAL CROSS SECTION", f"TCS TITLE : {t}", f"DX/NH-999X/TCS/{i + 1:02d}", rev, date)
            pdf.t(60, 60, t, 16, True)
            pdf.t(60, 80, f"TCS TITLE : {t} : {d['desc'].upper()}", 9)
            # cross-section elements from the centreline outwards (one side mirrored)
            els = [("MEDIAN", d["median"])]
            half = [("CARRIAGEWAY", d["carriageway"]), ("PAVED SHOULDER", d["paved_shoulder"])]
            if d["earthen_shoulder"]:
                half.append(("EARTHEN SHOULDER", d["earthen_shoulder"]))
            if d["service_road"]:
                half += [("SEPARATOR", 1.5), ("SERVICE ROAD", d["service_road"])]
            seq = list(reversed(half)) + els + half
            total = sum(v for _, v in seq)
            scale = (W - 200) / d["row"]
            x = 100 + (W - 200 - total * scale) / 2
            yb = 330
            p.draw_line((100, yb + 60), (W - 100, yb + 60), width=0.8)  # ground
            for k, (name, v) in enumerate(seq):
                r = pymupdf.Rect(x, yb, x + v * scale, yb + 14)
                p.draw_rect(r, width=0.8)
                lab_y = yb - 24 - (k % 3) * 22
                pdf.t(r.x0 + 1, lab_y, name, 6.5)
                pdf.t(r.x0 + 1, lab_y + 9, f"{v:.3f}", 7)
                p.draw_line((r.x0, yb - 6), (r.x1, yb - 6), width=0.4)
                x = r.x1
            p.draw_line((100, yb + 100), (W - 100, yb + 100), width=0.5)
            pdf.t(W / 2 - 40, yb + 96, f"PROW {d['row']:.3f} m", 8, True)
            pdf.t(W / 2 - 60, yb + 120, "CAMBER 2.5%    EARTHEN SHOULDER CAMBER 3.0%", 7)
            for k, (lay, th) in enumerate(CRUST):
                pdf.t(80, 470 + k * 11, f"{th} mm {lay.upper()}" + (" (8% effective CBR)" if lay == "Subgrade" else ""), 7)
            pdf.t(80, 545, "NOTES :", 7, True)
            pdf.t(80, 556, "1) ALL DIMENSIONS ARE IN METRES UNLESS OTHERWISE MENTIONED.", 6.5)
            pdf.t(80, 566, "2) TCS LOCATIONS AS PER THE TCS SCHEDULE / SCHEDULE-B.", 6.5)
            T["types"][t] = {k2: d[k2] for k2 in ("carriageway", "paved_shoulder", "earthen_shoulder", "median", "service_road", "row")} | {"page": pdf.pno}
            if t == "TCS-2":
                self.at("D19", page=pdf.pno, text="PAVED SHOULDER 1.500")
        T["revision"], T["date"], T["crust_mm"] = rev, date, {a: b for a, b in CRUST}
        T["pages"] = pdf.pno
        pdf.save(self.path("TCSD"))

    # ------------------------------------------------------------------ Plan & profile (A3, 6 sheets x 5 km)
    def plan_profile(self):
        pdf, T = Pdf(A3L, header=False, title="Plan and Profile"), self.doc("PP")
        W, H = A3L.width, A3L.height
        pvis = [START + 2000 * i for i in range(16)]
        elev = [250.0]
        for g in self.grades:
            elev.append(round(elev[-1] + g * 20, 3))
        T["sheets"], T["callouts"], T["curve_boxes"], T["grades"], T["structure_table"] = [], [], [], [], []
        for k in range(6):
            s, e = START + 5000 * k, START + 5000 * (k + 1)
            last = k == 5
            inside = lambda m: s <= m < e or (last and m == e)
            p = pdf.new_page()
            title_block(pdf, "PLAN AND PROFILE", f"FROM CH. {ch(s)} TO CH. {ch(e)}", f"DX/NH-999X/P&P/{k + 1:02d}", self.rev, self.date)
            T["sheets"].append({"page": pdf.pno, "from_m": s, "to_m": e})
            X = lambda m: 70 + (m - s) / 5000 * (W - 140)
            y0 = 250
            p.draw_line((X(s), y0), (X(e), y0), width=1.0)
            for off in (-14, 14):
                p.draw_line((X(s), y0 + off), (X(e), y0 + off), width=0.3, dashes="[4] 0")
            for m in range(s, e + 1, 100):
                p.draw_line((X(m), y0 - 3), (X(m), y0 + 3), width=0.4)
                if m % 500 == 0:
                    pdf.t(X(m) - 10, y0 + 24, ch(m), 6)
            pdf.t(60, 40, f"{ch(s)} to {ch(e)}", 9, True)
            pdf.t(60, 52, f"DESIGN SPEED (V) = {self.w['design_speed']} km/h      PROPOSED ROW = 60.0 m      PLAN: 1:2500", 7)
            pdf.t(60, 64, "LEGEND: PROP. ROAD CENTRE  |  PROPOSED ROW  |  ROAD SIDE STRUCTURE  |  ROAD INTERSECTION", 6)
            for c in self.curves:
                if not inside(c["start"]):
                    continue
                bx = min(X(c["start"]), W - 190)
                box = pymupdf.Rect(bx, 85, bx + 120, 165)
                p.draw_rect(box, width=0.5)
                dg = math.degrees(c["delta"]); dd, mm_ = int(dg), int((dg - int(dg)) * 60); ss_ = int(round(((dg - dd) * 60 - mm_) * 60)) % 60
                lines = [f"HIP CH. {chf(c['hip'])} KM", f"R = {c['R']:.3f} m", f"Lc = {c['length']:.3f} m", f"Ls1 = {c['Ls']:.3f} m",
                         f"Ls2 = {c['Ls']:.3f} m", f"DEFLECTION = {dd}° {mm_:02d}' {ss_:02d}\"", f"Design Speed (V) = {c['speed']} km/h", f"e(%) = {c['e']:.1f}"]
                for j, l in enumerate(lines):
                    pdf.t(box.x0 + 3, box.y0 + 9 + j * 9, l, 6)
                p.draw_line((X(c["start"]), y0 - 5), (X(c["start"] + c["length"]), y0 - 5), width=1.6)
                pdf.t(X(c["start"]), y0 - 9, f"R={c['R']}m  L={c['length']:.1f}m", 5.5)
                T["curve_boxes"].append({"page": pdf.pno, "hip_m": round(c["hip"], 2), "start_m": c["start"], "radius_m": c["R"],
                                         "length_m": c["length"], "Ls_m": c["Ls"], "speed_kmph": c["speed"], "e_pct": c["e"]})
            lst = [x for x in self.v["PP"] if inside(x["ch"])]
            for j, st in enumerate(lst):
                yc = 290 + (j % 3) * 38
                p.draw_line((X(st["ch"]), y0 + 3), (X(st["ch"]), yc - 7), width=0.3)
                tname = "BOX CULVERT" if st["type"] == "BOX" else ("HPC" if st["type"] == "PIPE" else NAMES[st["type"]].upper() if st["type"] in ("MJB", "MNB") else st["type"])
                span = f"{st['n']}X{st['span']:g}Øm" if st["type"] == "PIPE" else f"{st['n']}X{st['span']:g}m"
                for i2, l in enumerate([f"TYPE: {tname}", f"CHAINAGE:{ch(st['ch'])}", f"SPAN: {span}"]):
                    pdf.t(X(st["ch"]) + 2, yc + i2 * 8, l, 5.5)
                T["callouts"].append({"page": pdf.pno, "type": st["type"], "chainage_m": st["ch"], "nspans": st["n"], "span_m": st["span"]})
                if st["ch"] == 13050:
                    self.at("D12", page=pdf.pno, text="SPAN: 1X3m")
                # structure-detail strip in the profile band (second token, as on real sheets): type / chainage / span
                short = {"BOX": "B.C", "PIPE": "HPC"}.get(st["type"], tname)
                for i2, l in enumerate([short, ch(st["ch"]), f"{st['n']}X{st['span']:.1f} M"]):
                    pdf.t(X(st["ch"]) + 2, 500 + i2 * 8, l, 5.5)
                T["structure_table"].append({"page": pdf.pno, "type": st["type"], "chainage_m": st["ch"],
                                             "nspans": st["n"], "span_m": st["span"]})
            if self.on("D09") and inside(30820):
                self.at("D09", page=pdf.pno, text="no callout near CHAINAGE:30+820")
            for c_, t_, l_, r_ in self.w["junctions"]:
                if inside(c_):
                    p.draw_line((X(c_), y0 - 14), (X(c_), y0 - 40), width=0.3)
                    pdf.t(X(c_) + 2, y0 - 44, f"TYPE: {t_.upper()}", 5.5); pdf.t(X(c_) + 2, y0 - 36, f"CHAINAGE:{ch(c_)}", 5.5)
                    T["callouts"].append({"page": pdf.pno, "type": "JUNCTION", "chainage_m": c_, "junction_type": t_})
            # profile band
            pb = pymupdf.Rect(60, 430, W - 60, 640)
            p.draw_rect(pb, width=0.5)
            pdf.t(64, 442, "PROFILE   HOR: 1:2500   VER: 1:250", 6)
            pdf.t(64, 492, "STRUCTURE DETAILS (TYPE / CHAINAGE / SPAN)", 5.5)
            Y = lambda z: 620 - (z - 200) * 1.2
            pts = [(X(m), Y(z)) for m, z in zip(pvis, elev) if s - 2000 < m < e + 2000]
            for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                xa2, xb2 = max(xa, X(s)), min(xb, X(e))
                if xb2 > xa2:
                    fa = (xa2 - xa) / (xb - xa); fb = (xb2 - xa) / (xb - xa)
                    p.draw_line((xa2, ya + (yb - ya) * fa), (xb2, ya + (yb - ya) * fb), width=0.9)
            for i2, g in enumerate(self.grades):
                a, b = pvis[i2], pvis[i2 + 1]
                mid = (max(a, s) + min(b, e)) / 2
                if min(b, e) - max(a, s) > 300:
                    pdf.t(X(mid) - 20, 600, f"G={g:.2f}%", 6.5); pdf.t(X(mid) - 20, 609, f"L={b - a:.2f}m", 6)
                    T["grades"].append({"page": pdf.pno, "from_m": a, "to_m": b, "grade_pct": g})
                    if i2 == 6 and self.on("D28"):
                        self.at("D28", page=pdf.pno, text=f"G={g:.2f}%")
            for i2, m in enumerate(pvis):
                if inside(m) and 0 < i2 < 15:
                    pdf.t(X(m) - 18, 470, f"PVI CH. {ch(m)}", 5.5); pdf.t(X(m) - 18, 478, f"EL. {elev[i2]:.3f}", 5.5)
            pdf.t(64, 655, "FRL (m)  |  ERL/EGL AT CENTER (m)  |  SUPER ELEVATION (%)", 6)
        T["pvis"] = [{"chainage_m": m, "elevation_m": z} for m, z in zip(pvis, elev)]
        T["revision"], T["pages"] = self.rev, pdf.pno
        self.elev = elev
        pdf.save(self.path("PP"))

    # ------------------------------------------------------------------ GAD sheets (A3)
    def gads(self):
        pdf, T = Pdf(A3L, header=False, title="General Arrangement Drawings"), self.doc("GAD")
        W, H = A3L.width, A3L.height
        T["sheets"] = []
        for i, s in enumerate(self.v["GAD"]):
            p = pdf.new_page()
            name = NAMES[s["type"]].upper()
            title_block(pdf, "GENERAL ARRANGEMENT DRAWING", f"STRUCTURE: {name}   CHAINAGE: {ch(s['ch'])}", f"DX/NH-999X/GAD/{i + 1:02d}", self.rev, self.date)
            pdf.t(60, 50, f"GENERAL ARRANGEMENT DRAWING OF {name} AT CH. {ch(s['ch'])}", 13, True)
            total = s["n"] * s["span"]
            pdf.t(60, 90, "ELEVATION", 9, True)
            x0, x1, yd = 120, 820, 200
            sc = (x1 - x0) / total
            p.draw_rect(pymupdf.Rect(x0, yd, x1, yd + 10), width=0.8)  # deck
            for k in range(s["n"] + 1):
                xx = x0 + k * s["span"] * sc
                p.draw_line((xx, yd + 10), (xx, yd + 90), width=1.2 if k in (0, s["n"]) else 0.8)
            p.draw_line((x0 - 30, yd + 90), (x1 + 30, yd + 90), width=0.5)
            ydim = yd + 115
            p.draw_line((x0, ydim), (x1, ydim), width=0.4)
            for k in range(s["n"]):
                xa = x0 + k * s["span"] * sc
                p.draw_line((xa, ydim - 4), (xa, ydim + 4), width=0.4)
                pdf.t(xa + s["span"] * sc / 2 - 12, ydim - 3, f"{s['span'] * 1000:.0f}", 7)
            p.draw_line((x1, ydim - 4), (x1, ydim + 4), width=0.4)
            p.draw_line((x0, ydim + 20), (x1, ydim + 20), width=0.4)
            pdf.t((x0 + x1) / 2 - 50, ydim + 17, f"OVERALL LENGTH = {total * 1000:.0f}", 7)
            pdf.t((x0 + x1) / 2 + 4, yd - 8, f"CL OF {s['type']} CH. {ch(s['ch'])}", 6.5)
            p.draw_line(((x0 + x1) / 2, yd - 20), ((x0 + x1) / 2, yd + 100), width=0.3, dashes="[6 2] 0")
            if s["vc"]:
                p.draw_line((x0 + 15, yd + 10), (x0 + 15, yd + 90), width=0.4)
                pdf.t(x0 + 18, yd + 55, f"{s['vc'] * 1000:.0f}", 7)
            pdf.t(60, 380, "PLAN", 9, True)
            pr = pymupdf.Rect(x0, 400, x1, 400 + s["width"] * 6)
            p.draw_rect(pr, width=0.8)
            p.draw_line((x1 + 20, pr.y0), (x1 + 20, pr.y1), width=0.4)
            pdf.t(x1 + 24, (pr.y0 + pr.y1) / 2, f"{s['width'] * 1000:.0f}", 7)
            notes = ["NOTES:", "1. ALL DIMENSIONS ARE IN MM UNLESS OTHERWISE MENTIONED.",
                     f"2. SPAN ARRANGEMENT : {s['n']} x {s['span']:.3f} m", f"3. OVERALL LENGTH : {total:.3f} m",
                     f"4. OVERALL WIDTH OF DECK : {s['width']:.3f} m", "5. CARRIAGEWAY : 2 x 11.000 m",
                     f"6. SKEW ANGLE : {s['skew']}°"]
            if s["vc"]:
                notes.append(f"7. MIN. VERTICAL CLEARANCE : {s['vc']:.3f} m")
            for k, l in enumerate(notes):
                pdf.t(860, 90 + k * 12, l, 7, k == 0)
            d = self.struct_truth(s, pdf.pno)
            d["carriageway_m"] = 11.0
            T["sheets"].append(d)
            if s["ch"] == 14250: self.at("D20", page=pdf.pno, text="3 x 32.000 m")
            if s["ch"] == 12180: self.at("D21", page=pdf.pno, text="24.000 m")
            if s["ch"] == 19060: self.at("D22", page=pdf.pno, text="4.500 m")
            if s["ch"] == 28450: self.at("D24", page=pdf.pno, text="MINOR BRIDGE AT CH. 28+450")
        if self.on("D23"):
            self.at("D23", page=None, text="no sheet for SVUP 24+380 (expected between the LVUP 19+060 and VUP 27+900 sheets)")
        T["pages"] = pdf.pno
        pdf.save(self.path("GAD"))

    # ------------------------------------------------------------------ cost estimate (formulas + cached values)
    def estimate(self):
        T = self.doc("EST")
        wb = openpyxl.Workbook(); wb.remove(wb.active)
        wb.properties.creator = "Synthetic Generator"
        cache = {}

        def F(ws, ref, formula, value):
            ws[ref] = formula; cache[(ws.title, ref)] = value
            return value

        L = END - START
        recap = wb.create_sheet("RECAP")
        mes = wb.create_sheet("Mes-MCW"); mes.sheet_state = "hidden"
        mcw = wb.create_sheet("Abs-MCW")
        srs = wb.create_sheet("Abs-SR")
        br = wb.create_sheet("Bridge")
        gs = wb.create_sheet("Grade Separator")
        cv = wb.create_sheet("Culvert")
        jn = wb.create_sheet("Abs-Junction")
        bb = wb.create_sheet("Abs-Bus Bay")
        tl = wb.create_sheet("Abs-Toll")
        T["sheets"] = wb.sheetnames
        T["hidden_sheets"] = ["Mes-MCW"]
        T["formula_cells"], T["overrides"], T["errors"], T["duplicates"] = [], [], [], []

        def abstract(ws, title, items, rates):
            """items: (description, unit, qty_formula or None, qty value). Returns total cell, total value."""
            ws["A1"] = "Name of Work: " + PROJECT
            ws["B2"] = "A B S T R A C T   S H E E T"
            ws["B3"] = title
            for c, h in zip("ABCDEFG", ["Sr. No.", "Quantity", "Unit", "Description of Items", "Rate", "Per", "Amount"]):
                ws[f"{c}4"] = h
            r, tot, rows = 5, 0.0, []
            for i, ((desc, unit, qf, q), rate) in enumerate(zip(items, rates)):
                ws[f"A{r}"] = i + 1
                if qf:
                    F(ws, f"B{r}", qf, q)
                else:
                    ws[f"B{r}"] = q
                ws[f"C{r}"], ws[f"D{r}"], ws[f"E{r}"], ws[f"F{r}"] = unit, desc, rate, unit
                amt = q * rate
                if ws.title == "Abs-MCW" and desc.startswith("Bituminous Concrete") and self.on("D29"):
                    amt = round(amt * 1.06)
                    ws[f"G{r}"] = amt
                    T["overrides"].append({"sheet": ws.title, "cell": f"G{r}", "value": amt, "expected": q * rate})
                    self.at("D29", sheet=ws.title, cell=f"G{r}")
                else:
                    F(ws, f"G{r}", f"=E{r}*B{r}", amt)
                rows.append({"row": r, "description": desc, "qty": q, "unit": unit, "rate": rate, "amount": amt, "amount_cell": f"G{r}"})
                tot += amt; r += 1
            ws[f"B{r}"] = "Total Rs."
            F(ws, f"G{r}", f"=SUM(G5:G{r - 1})", tot)
            T.setdefault("abstracts", {})[ws.title] = {"items": rows, "total_cell": f"G{r}", "total": tot}
            return f"G{r}", tot

        # Mes-MCW (hidden measurement) -> Abs-MCW
        mes["A1"] = "M E A S U R E M E N T   S H E E T  -  Main Carriageway"
        for c, h in zip("ABCDEFG", ["Sl. No.", "Description of Item", "Length (m)", "Width (m)", "Depth (m)", "Divisor", "Quantity"]):
            mes[f"{c}3"] = h
        mitems = [("Clearing and grubbing", "ha", L, 60, 1, 10000), ("Construction of embankment", "cum", L, 26, 1.5, 1),
                  ("Construction of subgrade", "cum", L, 24, 0.5, 1), ("Granular Sub-Base (GSB)", "cum", L, 20, 0.2, 1),
                  ("Wet Mix Macadam (WMM)", "cum", L, 19, 0.25, 1), ("Dense Bituminous Macadam (DBM)", "cum", L, 19, 0.10, 1),
                  ("Bituminous Concrete (BC) 40 mm", "cum", L, 19, 0.04, 1), ("Tack coat (two coats)", "sqm", L, 38, 1, 1),
                  ("Road marking with hot thermoplastic paint", "sqm", L, 0.6, 1, 1)]
        rates = [45000, 320, 450, 2100, 2300, 9800, 12500, 22, 650]
        items = []
        for i, (d, u, l, wd, dp, dv) in enumerate(mitems):
            r = 4 + i
            mes[f"A{r}"], mes[f"B{r}"], mes[f"C{r}"], mes[f"D{r}"], mes[f"E{r}"], mes[f"F{r}"] = i + 1, d, l, wd, dp, dv
            q = round(l * wd * dp / dv, 3)
            F(mes, f"G{r}", f"=C{r}*D{r}*E{r}/F{r}", q)
            items.append((d, u, f"='Mes-MCW'!G{r}", q))
        if self.on("D32"):
            k = next(i for i, it in enumerate(items) if it[0].startswith("Tack"))
            items.insert(k + 1, items[k]); rates.insert(k + 1, rates[k])
        mcw_cell, mcw_tot = abstract(mcw, "Sub Estimate No. 1 : Main Carriageway", items, rates)
        if self.on("D32"):
            it = [x for x in T["abstracts"]["Abs-MCW"]["items"] if x["description"].startswith("Tack")]
            self.at("D32", sheet="Abs-MCW", cell=f"D{it[0]['row']}:D{it[1]['row']}")
            T["duplicates"].append({"sheet": "Abs-MCW", "rows": [x["row"] for x in it]})
        # service roads
        sr_len = sum(2 * (b - a) for a, b, t in self.w["tcs"] if TCS_TYPES[t]["service_road"] > 0)
        srs["C2"], srs["D2"] = "Length of service/slip road (m)", sr_len
        sr_cell, sr_tot = abstract(srs, "Sub Estimate No. 2 : Service Roads", [
            ("Service road flexible pavement (7.0 m)", "sqm", "=D2*7", sr_len * 7), ("Covered drain along service road", "m", "=D2*1", sr_len)], [1450, 3200])
        T["service_road_length_m"] = sr_len

        def struct_sheet(ws, title, lst, rate_of, omit_last=False):
            ws["A1"] = "Name of Work: " + PROJECT; ws["A2"] = title
            for c, h in zip("ABCDEFGHIJKL", ["Sl. No.", "Chainage", "Structure", "Skew", "Nos", "x", "Span (m)", "Proposal", "Deck width (m)", "Slab Area (sqm)", "Amount (Rs.)", "Rate per Sqm"]):
                ws[f"{c}3"] = h
            out, tot = [], 0.0
            for i, s in enumerate(lst):
                r = 4 + i
                ws[f"A{r}"], ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = i + 1, s["ch"], NAMES[s["type"]], s["skew"]
                ws[f"E{r}"], ws[f"F{r}"], ws[f"G{r}"], ws[f"H{r}"], ws[f"I{r}"] = s["n"], "x", s["span"], "New Construction", s["width"]
                area = round(s["n"] * s["span"] * s["width"], 3)
                F(ws, f"J{r}", f"=E{r}*G{r}*I{r}", area)
                rate = rate_of(s); ws[f"L{r}"] = rate
                amt = area * rate
                F(ws, f"K{r}", f"=J{r}*L{r}", amt)
                out.append({"row": r, "chainage_m": s["ch"], "type": s["type"], "nspans": s["n"], "span_m": s["span"], "width_m": s["width"], "amount": amt})
                if not (omit_last and i == len(lst) - 1):
                    tot += amt
            r = 4 + len(lst)
            last = r - 2 if omit_last else r - 1
            ws[f"C{r}"] = "Total"
            F(ws, f"K{r}", f"=SUM(K4:K{last})", tot)
            T.setdefault("structure_sheets", {})[ws.title] = {"rows": out, "total_cell": f"K{r}", "total": tot}
            return f"K{r}", tot, r

        bl = [s for s in self.v["EST"] if s["type"] in ("MJB", "MNB")]
        br_cell, br_tot, _ = struct_sheet(br, "Sub Estimate No. 3 : Bridges", bl, lambda s: 90000 if s["type"] == "MJB" else 70000)
        for row in T["structure_sheets"]["Bridge"]["rows"]:
            if row["chainage_m"] == 35050: self.at("D08", sheet="Bridge", cell=f"B{row['row']}")
            if row["chainage_m"] == 21640: self.at("D10", sheet="Bridge", cell=f"G{row['row']}")
            if row["chainage_m"] == 33410: self.at("D11", sheet="Bridge", cell=f"I{row['row']}")
        gl = [s for s in self.v["EST"] if s["type"] in GS]
        gs_cell, gs_tot, gr = struct_sheet(gs, "Sub Estimate No. 4 : Grade Separators", gl, lambda s: 85000, omit_last=self.on("D31"))
        self.at("D31", sheet="Grade Separator", cell=f"K{gr}")
        # culverts
        cv["A1"] = "Name of Work: " + PROJECT; cv["A2"] = "Sub Estimate No. 5 : CD Works"
        for c, h in zip("ABCDEFGHI", ["Sr. No.", "Design Chainage", "Type of structure", "Nos", "x", "Span (m)", "Total width (m)", "Rate (Rs/sqm)", "Amount (Rs.)"]):
            cv[f"{c}3"] = h
        cl = [s for s in self.v["EST"] if s["type"] in ("BOX", "PIPE")]
        out, tot = [], 0.0
        for i, s in enumerate(cl):
            r = 4 + i
            rate = 60000 if s["type"] == "BOX" else 30000
            cv[f"A{r}"], cv[f"B{r}"], cv[f"C{r}"], cv[f"D{r}"], cv[f"E{r}"], cv[f"F{r}"], cv[f"G{r}"], cv[f"H{r}"] = i + 1, s["ch"], NAMES[s["type"]], s["n"], "x", s["span"], s["width"], rate
            amt = round(s["n"] * s["span"] * s["width"] * rate, 3)
            F(cv, f"I{r}", f"=D{r}*F{r}*G{r}*H{r}", amt)
            out.append({"row": r, "chainage_m": s["ch"], "type": s["type"], "nspans": s["n"], "span_m": s["span"], "amount": amt}); tot += amt
        r = 4 + len(cl)
        cv[f"C{r}"] = "Total"
        F(cv, f"I{r}", f"=SUM(I4:I{r - 1})", tot)
        T.setdefault("structure_sheets", {})["Culvert"] = {"rows": out, "total_cell": f"I{r}", "total": tot}
        cv_cell, cv_tot = f"I{r}", tot
        if self.on("D07"):
            prev = max(x["row"] for x in out if x["chainage_m"] < 26150)
            self.at("D07", sheet="Culvert", cell=f"B{prev}:B{prev + 1}")
        nj = len(self.w["junctions"]) - (1 if self.on("D36") else 0)
        jn_cell, jn_tot = abstract(jn, "Sub Estimate No. 6 : Junctions", [("Improvement of at-grade junction", "Nos", None, nj)], [2500000])
        self.at("D36", sheet="Abs-Junction", cell="B5")
        nb = len(self.w["bus_bays"]) - (1 if self.on("D35") else 0)
        bb_cell, bb_tot = abstract(bb, "Sub Estimate No. 7 : Bus Bays and Truck Lay-byes",
                                   [("Bus bay with passenger shelter", "Nos", None, nb), ("Truck lay-bye", "Nos", None, len(self.w["truck_laybyes"]))], [1800000, 6500000])
        self.at("D35", sheet="Abs-Bus Bay", cell="B5")
        tl_cell, tl_tot = abstract(tl, "Sub Estimate No. 8 : Toll Plaza", [("Toll plaza (8 lanes) complete", "LS", None, 1)], [250000000])
        # RECAP
        recap["A1"] = "Name of Work: " + PROJECT
        recap["A2"] = "RECAPITULATION SHEET (HAM)"
        recap["A3"], recap["C3"] = "Length of Project (km)", L / 1000
        for c, h in zip("ABCD", ["Sr. No.", "Description", "Amount (Rs.)", "Amount (Rs. Cr.)"]):
            recap[f"{c}5"] = h
        subs = [("Sub Estimate No. 1 : Main Carriageway", "Abs-MCW", mcw_cell, mcw_tot), ("Sub Estimate No. 2 : Service Roads", "Abs-SR", sr_cell, sr_tot),
                ("Sub Estimate No. 3 : Bridges", "Bridge", br_cell, br_tot), ("Sub Estimate No. 4 : Grade Separators", "Grade Separator", gs_cell, gs_tot),
                ("Sub Estimate No. 5 : CD Works", "Culvert", cv_cell, cv_tot), ("Sub Estimate No. 6 : Junctions", "Abs-Junction", jn_cell, jn_tot),
                ("Sub Estimate No. 7 : Bus Bays and Truck Lay-byes", "Abs-Bus Bay", bb_cell, bb_tot), ("Sub Estimate No. 8 : Toll Plaza", "Abs-Toll", tl_cell, tl_tot)]
        civil = 0.0
        T["recap"] = []
        for i, (d, sh, cell, v) in enumerate(subs):
            r = 6 + i
            recap[f"A{r}"], recap[f"B{r}"] = i + 1, d
            F(recap, f"C{r}", f"='{sh}'!{cell}", v)
            F(recap, f"D{r}", f"=C{r}/10^7", v / 1e7)
            T["recap"].append({"row": r, "description": d, "sheet": sh, "amount": v})
            civil += v
        r = 6 + len(subs)
        recap[f"B{r}"] = "Total Civil Cost"
        F(recap, f"C{r}", f"=SUM(C6:C{r - 1})", civil); F(recap, f"D{r}", f"=C{r}/10^7", civil / 1e7)
        if self.on("D30"):
            recap[f"E{r}"] = f"=C{r}-#REF!"
            cache[("RECAP", f"E{r}")] = "#REF!"
            T["errors"].append({"sheet": "RECAP", "cell": f"E{r}", "value": "#REF!"})
            self.at("D30", sheet="RECAP", cell=f"E{r}")
        gst = round(civil * 0.18, 2)
        recap[f"B{r + 1}"] = "GST @ 18%"
        F(recap, f"C{r + 1}", f"=C{r}*0.18", gst); F(recap, f"D{r + 1}", f"=C{r + 1}/10^7", gst / 1e7)
        tpc = civil + gst
        recap[f"B{r + 2}"] = "Total Project Cost (TPC)"
        F(recap, f"C{r + 2}", f"=C{r}+C{r + 1}", tpc); F(recap, f"D{r + 2}", f"=C{r + 2}/10^7", tpc / 1e7)
        T["civil_cost_rs"], T["gst_pct"], T["gst_rs"], T["tpc_rs"] = round(civil, 2), 18, gst, round(tpc, 2)
        T["tpc_cell"], T["civil_cell"], T["project_length_cell"] = f"RECAP!C{r + 2}", f"RECAP!C{r}", "RECAP!C3"
        T["formula_cells"] = sorted(f"{s}!{c}" for (s, c), v in cache.items())
        T["uncached_formula_cells"] = []
        self.tpc, self.civil = tpc, civil
        self.save_xlsx(wb, cache, self.path("EST"))

    def save_xlsx(self, wb, cache, path):
        bio = io.BytesIO(); wb.save(bio)
        idx = {ws.title: i + 1 for i, ws in enumerate(wb.worksheets)}
        per = {}
        for (sh, ref), v in cache.items():
            per.setdefault(f"xl/worksheets/sheet{idx[sh]}.xml", {})[ref] = v
        zin, zout_b = zipfile.ZipFile(bio), io.BytesIO()
        with zipfile.ZipFile(zout_b, "w", zipfile.ZIP_DEFLATED) as zout:
            for name in sorted(zin.namelist()):
                data = zin.read(name).decode("utf-8")
                if name in per:
                    vals = per[name]

                    def fix(mo):
                        ref, f = mo.group(1), mo.group(2)
                        if ref not in vals:
                            return mo.group(0)
                        v = vals[ref]
                        if isinstance(v, str):
                            return f'<c r="{ref}" t="e"><f>{f}</f><v>{v}</v></c>'
                        return f'<c r="{ref}"><f>{f}</f><v>{repr(float(v)) if isinstance(v, float) else v}</v></c>'
                    data, n = re.subn(r'<c r="([A-Z]+\d+)"><f>([^<]*)</f><v\s*/></c>', fix, data)
                if name == "docProps/core.xml":
                    data = re.sub(r"(<dcterms:(?:created|modified)[^>]*>)[^<]*", r"\g<1>2026-12-01T09:00:00Z", data)
                zi = zipfile.ZipInfo(name, ZIP_DT); zi.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(zi, data.encode("utf-8"))
        Path(path).write_bytes(zout_b.getvalue())

    # ------------------------------------------------------------------ curve report
    def curve_report(self):
        T = self.doc("CR")
        wb = openpyxl.Workbook(); wb.remove(wb.active)
        wb.properties.creator = "Synthetic Generator"
        hcr, hd, vcr, vd = wb.create_sheet("HCR"), wb.create_sheet("HCR Data"), wb.create_sheet("VCR"), wb.create_sheet("VCR DATA")
        hd.sheet_state = vd.sheet_state = "hidden"
        hcr["A1"], hcr["B1"] = "Project", PROJECT
        hcr["A2"] = "Horizontal Alignment Report"
        for c, h in zip("ABCDEFGHIJ", ["Sr. No.", "Start Station", "End Station", "HIP Station", "Radius", "Transition Length", "Hand of Arc", "Design Speed", "Super Elevation (%)", "Deflection Angle"]):
            hcr[f"{c}3"] = h
        T["curves"] = []
        for i, c in enumerate(self.curves):
            r = 4 + i
            hcr[f"A{r}"], hcr[f"B{r}"], hcr[f"C{r}"], hcr[f"D{r}"] = i + 1, f"{chf(c['start'])}m", f"{chf(c['start'] + c['length'])}m", f"{chf(c['hip'])}m"
            hcr[f"E{r}"], hcr[f"F{r}"], hcr[f"G{r}"] = f"{c['R']:.3f}m", f"{c['Ls']:.3f}m", "Left" if c["dir"] > 0 else "Right"
            hcr[f"H{r}"], hcr[f"I{r}"], hcr[f"J{r}"] = f"{c['speed']} km/h", c["e"], f"{math.degrees(c['delta']):.4f}"
            T["curves"].append({"row": r, "start_m": c["start"], "end_m": c["start"] + c["length"], "hip_m": round(c["hip"], 2), "radius_m": c["R"],
                                "Ls_m": c["Ls"], "hand": "Left" if c["dir"] > 0 else "Right", "speed_kmph": c["speed"], "e_pct": c["e"]})
            if c["start"] == 23300: self.at("D25", sheet="HCR", cell=f"E{r}")
            if c["start"] == 31100: self.at("D26", sheet="HCR", cell=f"H{r}")
            if c["start"] == 28800: self.at("D27", sheet="HCR", cell=f"I{r}")
        for c, h in zip("ABCDEFGH", ["No.", "Type", "Start Station", "End Station", "Length", "Radius", "Design Speed", "Radius (km)"]):
            hd[f"{c}1"] = h
        pos, r, k = START, 2, 1
        for c in self.curves + [None]:
            segs = []
            nxt = c["start"] if c else END
            if nxt > pos:
                segs.append(("Line", pos, nxt, "", self.w["design_speed"]))
            if c:
                segs.append(("Curve", c["start"], c["start"] + c["length"], c["R"], c["speed"]))
                pos = c["start"] + c["length"]
            for typ, a, b, R, v in segs:
                hd[f"A{r}"], hd[f"B{r}"], hd[f"C{r}"], hd[f"D{r}"], hd[f"E{r}"], hd[f"F{r}"], hd[f"G{r}"] = k, typ, a, b, round(b - a, 3), R, f"{v} km/h"
                if typ == "Curve":
                    hd[f"H{r}"] = f"=F{r}/1000"  # uncached formula, as in CAD exports
                r += 1; k += 1
        vcr["A1"], vcr["B1"] = "Project", PROJECT
        vcr["A2"] = "Vertical Profile Report"
        for c, h in zip("ABCDEFGHIJ", ["Sr. No.", "PVI Station", "PVI Elevation", "Grade In", "Grade Out", "A (Grade Change)", "Profile Curve Type", "K Value", "Design Speed", "Profile Curve Length"]):
            vcr[f"{c}3"] = h
            vd[f"{c}1"] = h
        T["pvis"] = []
        for i in range(16):
            m = START + 2000 * i
            gi = self.grades[i - 1] / 100 if i > 0 else None
            go = self.grades[i] / 100 if i < 15 else None
            row = [i + 1, f"{chf(m)}m", f"{self.elev[i]:.3f}m", gi, go]
            d = {"chainage_m": m, "elevation_m": self.elev[i], "grade_in": gi, "grade_out": go}
            if gi is not None and go is not None:
                A = round(abs(go - gi), 5); typ = "Crest" if gi > go else "Sag"; K = 150 if typ == "Crest" else 75
                row += [A, typ, K, f"{self.w['design_speed']} km/h", f"{K * A * 100:.3f}m"]
                d.update(type=typ, K=K, length_m=round(K * A * 100, 3))
            for j, v in enumerate(row):
                vcr.cell(row=4 + i, column=j + 1, value=v)
                vd.cell(row=2 + i, column=j + 1, value=v)
            T["pvis"].append(d)
        self.at("D28", sheet="VCR", cell="E10")
        T["sheets"], T["hidden_sheets"] = wb.sheetnames, ["HCR Data", "VCR DATA"]
        self.save_xlsx(wb, {}, self.path("CR"))

    # ------------------------------------------------------------------ KMZ
    def kmz(self):
        T = self.doc("KMZ")
        lat0, lon0 = 21.10, 78.20
        def ll(x, y):
            return lon0 + x / (111320 * math.cos(math.radians(lat0))), lat0 + y / 110540
        x = y = 0.0; th = 0.4
        pts, km = [(x, y, th)], []
        curv = {}
        for c in self.curves:
            for m in range(c["start"], c["start"] + c["length"]):
                curv[m] = c["dir"] / c["R"]
        for m in range(START, END):
            k = curv.get(m, 0.0)
            th_mid = th + k / 2
            x += math.cos(th_mid); y += math.sin(th_mid); th += k
            if (m + 1 - START) % 20 == 0:
                pts.append((x, y, th))
        end = END - (400 if self.on("D44") else 0)
        cl = pts[: (end - START) // 20 + 1]
        fmt = lambda p: "%.9f,%.9f,0" % ll(p[0], p[1])
        chunks, i, n = [], 0, 0
        gap_at = (25000 - START) // 20
        while i < len(cl) - 1:
            j = min(i + 5, len(cl) - 1)
            seg = cl[i:j + 1]
            if n % 7 == 3:
                seg = list(reversed(seg))
            chunks.append(seg); n += 1
            i = j + 1 if i <= gap_at < j else j  # one 20 m gap near Ch. 25+000
        off = [(p[0] - 30 * math.sin(p[2]), p[1] + 30 * math.cos(p[2]), p[2]) for p in pts]
        ls = lambda seg: f"<LineString><tessellate>1</tessellate><coordinates>{' '.join(fmt(p) for p in seg)}</coordinates></LineString>"
        marks = "".join(f"<Placemark><name>{ch(m)}</name><Point><coordinates>{fmt(pts[(m - START) // 20])}</coordinates></Point></Placemark>"
                        for m in range(START, END + 1, 1000))
        kml = ('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>Alignment R2</name>'
               f"<Folder><name>Chainage</name>{marks}</Folder>"
               f"<Folder><name>Model</name><Placemark><name>Proposed Centreline</name><MultiGeometry>{''.join(ls(c) for c in chunks)}</MultiGeometry></Placemark>"
               f"<Placemark><name>PROW Boundary LHS</name><MultiGeometry>{''.join(ls(off[k:k + 11]) for k in range(0, len(off) - 1, 10))}</MultiGeometry></Placemark>"
               "</Folder></Document></kml>\n")
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
            zi = zipfile.ZipInfo("doc.kml", ZIP_DT); zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, kml.encode("utf-8"))
        self.path("KMZ").write_bytes(bio.getvalue())
        T.update(centreline_length_m=end - START, centreline_placemark="Proposed Centreline", linestrings=len(chunks),
                 reversed_linestrings=sum(1 for k in range(len(chunks)) if k % 7 == 3), gap_m=20, gap_near_m=25000,
                 vertex_spacing_m=20, other_line_placemarks=["PROW Boundary LHS"], chainage_points=list(range(START, END + 1, 1000)),
                 origin_lonlat=[lon0, lat0], note="geometry is tangents + circular arcs (no spirals) with the curve-report radii")
        self.at("D44", page=None, text="Proposed Centreline ends at about Ch. 39+600")

    # ------------------------------------------------------------------ main report
    def main_report(self):
        w, pdf, T = self.w, Pdf(title="Main Report"), self.doc("MR")
        end = 40150 if self.on("D01") else END
        speed = 80 if self.on("D33") else w["design_speed"]
        tpc = self.tpc + (12.5e7 if self.on("D34") else 0)
        S = self.v["B"]
        pdf.new_page()
        pdf.y = 200
        pdf.heading("DETAILED PROJECT REPORT", 18); pdf.heading("VOLUME I : MAIN REPORT", 14)
        pdf.para(PROJECT, 11); pdf.para(f"Revision {self.rev}, {self.date}", 10)
        pdf.new_page()
        pdf.heading("1. INTRODUCTION")
        pdf.para(f"1.1 The project highway starts at Design Ch. {ch(START)} near Demopur and ends at Design Ch. {ch(end)} near Testnagar. "
                 f"The total length of the project is {(end - START) / 1000:.3f} km. The terrain is plain/rolling.")
        self.at("D01", page=pdf.pno, text=f"{ch(end)} ... {(end - START) / 1000:.3f} km")
        T["limits"] = {"start_m": START, "end_m": end, "length_km": (end - START) / 1000, "page": pdf.pno}
        if self.on("D41"):
            pdf.para("1.2 The Sampleganj - Oldtown section of NH-998Y is proposed for four-laning under this package.")
            self.at("D41", page=pdf.pno, text="NH-998Y")
        pdf.heading("2. DESIGN STANDARDS")
        pdf.para(f"2.1 The geometric design follows IRC:SP:84-2019. The design speed adopted is {speed} km/h for the main carriageway.")
        pg = pdf.table(["Parameter", "Adopted Value"], [("Design Speed", f"{speed} km/h"), ("Carriageway", "2 x 7.0 m"), ("Paved Shoulder", "2.5 m"),
                                                         ("Earthen Shoulder", "1.5 m"), ("Median (raised)", "5.0 m"), ("Right of Way", "60 m")], [2, 1.5])
        T["params"] = {"design_speed_kmph": speed, "carriageway_m": 7.0, "paved_shoulder_m": 2.5, "earthen_shoulder_m": 1.5, "median_m": 5.0,
                       "row_m": 60.0, "design_msa": w["msa"], "design_cbr_pct": w["cbr"], "page": pg[0]}
        self.at("D33", page=pg[0], text=f"{speed} km/h")
        pdf.heading("3. TRAFFIC")
        pg = pdf.table(["Count Station", "Location (Ch.)", "AADT (Vehicles)", "AADT (PCU)"], [[a, ch(b), c, d] for a, b, c, d in w["aadt"]], [1, 1, 1, 1])
        T["aadt"] = [{"station": a, "chainage_m": b, "vehicles": c, "pcu": d, "page": pg[i]} for i, (a, b, c, d) in enumerate(w["aadt"])]
        pdf.para(f"3.2 Commercial traffic growth is taken as 5% per annum. Design traffic for 20 years is {w['msa']} msa.")
        pdf.heading("4. PAVEMENT DESIGN")
        pdf.para(f"4.1 Flexible pavement is designed as per IRC:37-2018 for {w['msa']} msa with an effective subgrade CBR of {w['cbr']:.0f}%.")
        pdf.table(["Layer", "Thickness (mm)"], [[a, b] for a, b in CRUST], [2, 1])
        pdf.heading("5. STRUCTURES")
        counts = {}
        for s in S:
            counts[s["type"]] = counts.get(s["type"], 0) + 1
        if self.on("D13"):
            counts["BOX"] -= 1  # the duplicate row is a schedule error; the report counts real structures
        if self.on("D15"):
            counts["MNB"] += 1
        rows = [[NAMES[t], counts.get(t, 0)] for t in ("MJB", "MNB", "VUP", "LVUP", "SVUP", "PUP", "BOX", "PIPE")]
        pg = pdf.table(["Type of Structure", "Nos."], rows, [2, 1])
        T["structure_counts"] = {t: counts.get(t, 0) for t in ("MJB", "MNB", "VUP", "LVUP", "SVUP", "PUP", "BOX", "PIPE")} | {"page": pg[0]}
        self.at("D15", page=pg[1], text=f"Minor Bridge {counts['MNB']}")
        pdf.heading("6. COST ESTIMATE")
        L = (END - START) / 1000
        rows = [("Civil Cost", f"{self.civil / 1e7:.2f}"), ("GST @ 18%", f"{self.civil * 0.18 / 1e7:.2f}"),
                ("Total Project Cost (TPC)", f"{tpc / 1e7:.2f}"), ("Civil Cost per km", f"{self.civil / 1e7 / L:.2f}")]
        pg = pdf.table(["Item", "Amount (Rs. Cr.)"], rows, [2, 1])
        T["cost"] = {"civil_cost_cr": round(self.civil / 1e7, 2), "gst_pct": 18, "tpc_cr": round(tpc / 1e7, 2), "civil_per_km_cr": round(self.civil / 1e7 / L, 2), "page": pg[2]}
        self.at("D34", page=pg[2], text=f"TPC {tpc / 1e7:.2f}")
        pdf.heading("7. CODES FOLLOWED")
        for c, t in CODES:
            pdf.para(f"- {c}: {t}", indent=10)
        if self.on("D43"):
            tmp = pymupdf.open(); tp = tmp.new_page()
            tp.insert_text((60, 100), "ANNEXURE 3.1 - TRAFFIC COUNT STATION SKETCHES (SCANNED)", fontsize=12)
            for k in range(6):
                tp.draw_rect(pymupdf.Rect(60, 140 + k * 100, 530, 220 + k * 100), width=1)
            pix = tp.get_pixmap(dpi=40, colorspace=pymupdf.csGRAY)
            pg = pdf.doc.new_page(width=A4.width, height=A4.height); pg.insert_image(pg.rect, pixmap=pix)
            tmp.close()
            self.at("D43", page=pdf.pno, text="image-only page")
            T["raster_pages"] = [pdf.pno]
        else:
            T["raster_pages"] = []
        T["pages"] = pdf.pno
        pdf.save(self.path("MR"))

    # ------------------------------------------------------------------ pavement report
    def pavement_report(self):
        w, pdf, T = self.w, Pdf(title="Pavement Design Report"), self.doc("PR")
        msa = 30 if self.on("D37") else w["msa"]
        cbr = 18.0 if self.on("D38") else w["cbr"]
        pdf.new_page()
        pdf.heading("PAVEMENT DESIGN REPORT", 15)
        pdf.heading("1. Design Traffic")
        pg = pdf.table(["Parameter", "Value"], [("Design period", "20 years"), ("Lane distribution factor (four-lane divided)", "0.75"),
                                                ("Vehicle damage factor", "4.5"), ("Commercial traffic growth rate", "5.0 %"),
                                                ("Cumulative design traffic", f"{msa} msa")], [2.5, 1.2])
        T["params"] = {"design_period_years": 20, "ldf": 0.75, "vdf": 4.5, "growth_pct": 5.0, "design_msa": msa, "page": pg[4]}
        self.at("D37", page=pg[4], text=f"{msa} msa")
        pdf.heading("2. Subgrade")
        tests = [(11000, 9.2), (16000, 8.4), (21000, 10.1), (26000, 8.0), (31000, 9.6), (36000, 8.8)]
        pdf.table(["Sample Ch.", "Soaked CBR (%)"], [[ch(a), f"{b:.1f}"] for a, b in tests], [1, 1])
        pdf.para(f"2.2 The design subgrade CBR adopted is {cbr:.0f}% (effective CBR {cbr:.0f}%).")
        T["params"].update(design_cbr_pct=cbr, effective_cbr_pct=cbr, cbr_tests=[{"chainage_m": a, "cbr_pct": b} for a, b in tests])
        self.at("D38", page=pdf.pno, text=f"design subgrade CBR adopted is {cbr:.0f}%")
        pdf.heading("3. Recommended Pavement Composition")
        pdf.table(["Layer", "Thickness (mm)"], [[a, b] for a, b in CRUST], [2, 1])
        T["crust_mm"] = {a: b for a, b in CRUST}
        pdf.para("Design as per IRC:37-2018.")
        T["pages"] = pdf.pno
        pdf.save(self.path("PR"))

    def run(self):
        self.out.mkdir(parents=True, exist_ok=True)
        self.sch_a(); self.sch_b(); self.sch_c(); self.sch_d(); self.tcs_schedule(); self.tcs_drawings()
        self.plan_profile(); self.gads(); self.estimate(); self.curve_report(); self.kmz(); self.main_report(); self.pavement_report()
        w = self.w
        self.truth["project"] = {"name": PROJECT, "nh": "NH-999X", "start_m": START, "end_m": END, "length_km": (END - START) / 1000,
                                 "design_speed_kmph": w["design_speed"], "terrain": "plain/rolling", "lanes": 4,
                                 "carriageway_m": 7.0, "lane_width_m": 3.5, "paved_shoulder_m": 2.5, "earthen_shoulder_m": 1.5,
                                 "median_m": 5.0, "row_m": 60.0, "design_msa": w["msa"], "design_cbr_pct": w["cbr"], "gst_pct": 18,
                                 "revision": self.rev, "tcs_types": TCS_TYPES}
        planted = []
        for did, fam, rule, doc, desc, also in DEFECTS:
            if not self.on(did):
                continue
            if did not in self.loc:
                raise RuntimeError(f"defect {did} was not located")
            planted.append({"id": did, "family": fam, "doc": FILES[doc][0], "role": FILES[doc][1], "expected_rule": rule,
                            "description": desc, **self.loc[did], "may_also_trigger": also})
        dump(self.out / "planted.json", planted)
        dump(self.out / "truth.json", self.truth)
        return planted


def dump(path, obj):
    text = json.dumps(obj, indent=1, ensure_ascii=False) + "\n"
    clean_text(text)
    Path(path).write_text(text, encoding="utf-8")


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def write_manifest(root, dirs):
    lines = []
    for d in dirs:
        for p in sorted(Path(d).iterdir()):
            if p.suffix.lower() in (".pdf", ".xlsx", ".kmz"):
                lines.append(f"{sha256(p)}  {p.resolve().relative_to(Path(root).resolve()).as_posix()}")
    (Path(root) / "MANIFEST.sha256").write_text("\n".join(lines) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--clean-out", required=True)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--no-manifest", action="store_true", help="do not rewrite MANIFEST.sha256 (determinism tests)")
    a = ap.parse_args(argv)
    planted = Gen(a.out, a.seed, [d[0] for d in DEFECTS]).run()
    Gen(a.clean_out, a.seed, []).run()
    if not a.no_manifest:
        write_manifest(Path(a.out).resolve().parent, [a.out, a.clean_out])
    print(f"defects={len(planted)} families={len({d['family'] for d in planted})} files={len(FILES)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
