"""T-25: editions (C18), schedule/volume completeness (C21, C22), foreign references (C29), revisions (C40),
unread pages (C41)."""
import tomllib
import unittest
from datetime import date

from samanvay.rules import completeness as M
from samanvay.rules.engine import load_register
from tests._rulefix import Pkg, fixture_copy, keys, run

RULES = ("C18", "C21", "C22", "C29", "C40", "C41")


class Editions(unittest.TestCase):
    def test_editions_file_rows_exist_and_match_code(self):
        ed = tomllib.loads(M.EDITIONS.read_text(encoding="utf-8"))
        reg = load_register()
        self.assertIn(ed["MoRTH"]["row"], reg)
        for code, spec in ed["codes"].items():
            self.assertIn(spec["row"], reg, code)
            self.assertEqual(reg[spec["row"]]["code"], code)
            self.assertIn(spec["current"], reg[spec["row"]]["edition"], code)


class SynthPackages(unittest.TestCase):
    def test_planted_defects_found(self):
        c, r = fixture_copy("synth_v1")
        out = run(c, r, *RULES)
        self.assertEqual(keys(out), ["code_edition:IRC:SP:73@scope",     # D40
                                     "code_edition:IRC:SP:84-2014",      # D39
                                     "foreign_text:NH-998Y",             # D41 (page text)
                                     "revision_mismatch:TCS_DRAWINGS@date",  # D42 (dated 15-03-2025)
                                     "unreadable_page:MAIN_REPORT@p4"])  # D43 (key carries the page list)
        for rule, role, page in (("C29", "MAIN_REPORT", 2),):
            f = [x for x in out["FINDING"] if x["rule_id"] == rule][0]
            ev = c.execute("SELECT x.page, f.source_role FROM evidence ev JOIN fact f ON f.id=ev.fact_id JOIN extract"
                           " x ON x.id=f.extract_id WHERE ev.finding_id=?", (f["id"],)).fetchall()
            self.assertIn((page, role), [tuple(e) for e in ev], rule)
        f = [x for x in out["FINDING"] if x["rule_id"] == "C41"][0]
        ev = c.execute("SELECT x.page, f.source_role FROM evidence ev JOIN fact f ON f.id=ev.fact_id JOIN extract x"
                       " ON x.id=f.extract_id WHERE ev.finding_id=?", (f["id"],)).fetchall()
        self.assertEqual([tuple(e) for e in ev], [(4, "MAIN_REPORT")])
        run(c, r, "C41")  # rerun: the coverage fact is reused, not duplicated
        self.assertEqual(c.execute("SELECT COUNT(*) FROM fact WHERE entity='page' AND attribute='not_read'").fetchone()[0], 1)

    def test_clean_package_no_findings(self):
        c, r = fixture_copy("synth_clean")
        self.assertEqual(keys(run(c, r, *RULES)), [])


class Logic(unittest.TestCase):
    def test_morth_revision_by_run_date(self):
        for started, want in (("2026-12-20", []), ("2027-02-01", ["code_edition:MoRTH-5"])):
            p = Pkg(started=started)
            p.fact("SCHEDULE_D", "code", "edition", "5th Revision", struct="MoRTH")
            p.fact("MAIN_REPORT", "code_ref", "edition", "5", struct="MORTH")
            self.assertEqual(keys(run(p.c, p.run, "C18")), want, started)

    def test_unverified_newer_edition_abstains(self):
        p = Pkg()
        p.fact("SCHEDULE_D", "code", "edition", "2015", struct="IRC:5")    # 2024 row is UNVERIFIED
        p.fact("SCHEDULE_D", "code", "edition", "2012", struct="IRC:37")   # 2018 row VERIFIED
        out = run(p.c, p.run, "C18")
        self.assertEqual(keys(out), ["code_edition:IRC:37-2012"])
        self.assertIn("code_edition:IRC:5-2015", keys(out, "NOT_VERIFIABLE"))

    def test_missing_schedule_and_volume(self):
        p = Pkg()
        for role in ("SCHEDULE_A", "SCHEDULE_B", "SCHEDULE_D", "MAIN_REPORT", "COST_ESTIMATE"):
            p.doc(role)
        self.assertEqual(keys(run(p.c, p.run, "C21")), ["missing_section:SCHEDULE_C"])
        self.assertEqual(keys(run(p.c, p.run, "C22")), ["missing_section:GAD", "missing_section:PAVEMENT_REPORT",
                                                        "missing_section:PLAN_PROFILE",
                                                        "missing_section:TCS_DRAWINGS"])

    def test_foreign_nh_and_revisions(self):
        names = {"MAIN_REPORT": "NH-999X Main Report R2.pdf", "SCHEDULE_B": "Schedule B NH-999X (R2).pdf",
                 "TCS_DRAWINGS": "TCS NH-999X R0 15-03-2025.pdf", "COST_ESTIMATE": "Estimate (R2) 01.12.2026.xlsx"}
        p = Pkg(names=names)
        for role in names:
            p.doc(role)
        p.fact("MAIN_REPORT", "param", "lanes", "4", page=1, text="Four-laning of NH-999X")
        p.fact("MAIN_REPORT", "param", "lanes", "4", page=2, text="four-laning of the Oldtown section of NH 998Y")
        p.fact("MAIN_REPORT", "param", "lanes", "4", page=3, text="NH-999X is a spur of NH-997 and ends at its "
               "junction with NH-996")   # stated reasons: not flagged
        p.fact("SCHEDULE_B", "param", "lanes", "4", page=1)
        self.assertEqual(keys(run(p.c, p.run, "C29")), ["foreign_text:NH-998Y"])
        self.assertEqual(keys(run(p.c, p.run, "C40")), ["revision_mismatch:TCS_DRAWINGS@date"])

    def test_title_block_revisions_from_page_text(self):
        p = Pkg()
        for role, txt in (("MAIN_REPORT", "Main Report\nRevision R2, 01-12-2026\n(5th Revision) specifications"),
                          ("GAD", "DRG NO X/GAD/01  REV:  R2  DATE: 01-12-2026"),
                          ("TCS_DRAWINGS", "TYPICAL CROSS SECTION  REV: R0  DATE: 15-03-2025")):
            p.fact(role, "page", "text", txt, page=1)
        # revision numbers are per-document counters: R0 vs R2 across documents is not compared; the date is
        self.assertEqual(keys(run(p.c, p.run, "C40")), ["revision_mismatch:TCS_DRAWINGS@date"])

    def test_mixed_revisions_inside_one_drawing_set(self):
        p = Pkg()
        p.fact("PLAN_PROFILE", "page", "text", "REV: R0 first issue / REV: R2 current", page=1)   # highest tag
        p.fact("PLAN_PROFILE", "page", "text", "REV: R2", page=2)
        p.fact("PLAN_PROFILE", "page", "text", "REV: R1", page=3)
        p.fact("GAD", "page", "text", "REV: R7", page=1)
        out = run(p.c, p.run, "C40")
        self.assertEqual(keys(out), ["revision_mismatch:PLAN_PROFILE"])
        self.assertIn("1 page(s) carry revision R1", out["FINDING"][0]["message"])

    def test_as_of_falls_back_to_today(self):
        p = Pkg(started="fixture")
        ctx = type("X", (), {"c": p.c, "run_id": p.run})()
        self.assertEqual(M._as_of(ctx), date.today())


if __name__ == "__main__":
    unittest.main()
