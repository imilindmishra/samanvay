"""T-39 static HTML report: one self-contained file, no external requests, ≥ 1 finding on synth_v1 with its
evidence crop inlined as base64, clause cards and the machine-generated label."""
import re, tempfile, unittest
from html.parser import HTMLParser
from pathlib import Path

from samanvay import LABEL, db, exports, html_report
from tests import synth_run


class Collect(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs, self.findings, self.tags = [], 0, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append(tag)
        self.refs += [(tag, k, v) for k, v in attrs if k in ("src", "href", "action", "srcset", "data") and v]
        if tag == "details" and "rep-finding" in (a.get("class") or ""):
            self.findings += 1


class HtmlReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = Path(cls.tmp.name)
        c = db.connect(t / "r.db")
        cls.fx = synth_run.build(c)
        cls.out = html_report.build(c, cls.fx["run"], t / "report.html", run_dir=t / "runs" / "1",
                                    input_root=synth_run.SYNTH, metrics={"precision": "n/a (synthetic test)"})
        cls.html = Path(cls.out).read_text(encoding="utf-8")
        cls.small = html_report.build(c, cls.fx["run"], t / "small.html", run_dir=t / "runs" / "1", image_budget=10)
        c.close()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_self_contained_no_external_requests(self):
        p = Collect()
        p.feed(self.html)
        self.assertGreaterEqual(p.findings, 1)
        self.assertNotIn("link", p.tags)  # CSS inlined, no stylesheet links
        self.assertFalse([r for r in p.refs if "http" in r[2].lower() or r[2].startswith("//")], p.refs)
        self.assertFalse(re.search(r"""(src|href)\s*=\s*["']?\s*(https?:)?//""", self.html, re.I))
        self.assertFalse(re.search(r"@import|url\(\s*['\"]?(https?:)?//", self.html, re.I))
        self.assertTrue(all(r[2].startswith("data:image/png;base64,") for r in p.refs if r[1] == "src"))
        self.assertIn("--sev-critical", self.html)  # T-49 tokens inlined

    def test_content(self):
        self.assertIn(LABEL, self.html)
        self.assertIn("No cloud AI · no outbound calls", self.html)
        self.assertGreaterEqual(self.html.count('src="data:image/png;base64,'), 3)  # both sides + more crops
        self.assertIn('class="cellcard"', self.html)                                 # XLSX cell card
        self.assertIn("clause-status", self.html)                                     # clause card for R001
        self.assertIn(exports.obs_id(self.fx["nv"]), self.html)                       # abstentions shown, not hidden
        self.assertIn("Coverage", self.html)
        self.assertIn("n/a (synthetic test)", self.html)

    def test_image_budget(self):
        small = Path(self.small).read_text(encoding="utf-8")
        self.assertNotIn("data:image/png;base64,", small)
        self.assertIn("evidence images omitted", small)


if __name__ == "__main__":
    unittest.main()
