"""Browser test of the judge's path (plan item 9) on the synthetic demo, in the installed Chrome via Playwright.

Landing -> open demo -> findings (label shown, Critical first) -> agreement matrix -> coverage -> sign in -> accept a
finding -> exports download; at a laptop and a phone size. No JS errors allowed. Skipped when Playwright or Chrome is
missing (development-only tools: never in the product image).
"""
import shutil, tempfile, unittest
from pathlib import Path

from samanvay import LABEL
from samanvay.web import app as webapp, auth
from tests.test_web import PW, Server

try:
    from playwright.sync_api import sync_playwright
except ImportError:                      # pragma: no cover
    sync_playwright = None
CHROME = shutil.which("google-chrome") or shutil.which("google-chrome-stable")
SIZES = [(1366, 768), (390, 844)]


@unittest.skipUnless(sync_playwright and CHROME, "playwright or Chrome not installed (development-only)")
class JudgePath(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from samanvay import demo
        cls.tmp = tempfile.TemporaryDirectory()
        dbp = Path(cls.tmp.name) / "app.db"
        cls.run_id = demo.seed(dbp)["run_id"]
        c = auth.connect(str(dbp))
        auth.create_user(c, "judge1", PW, "viewer")      # judges are viewers: decisions go to their sandbox
        c.commit(); c.close()
        cls.srv = Server(webapp.create_app(str(dbp)))
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(executable_path=CHROME, headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.srv.stop(); cls.tmp.cleanup()

    def walk(self, width, height):
        ctx = self.browser.new_context(viewport={"width": width, "height": height})
        page, errors = ctx.new_page(), []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(15000)
        base = self.srv.base
        page.goto(base + "/")
        page.get_by_role("button", name="Open the demo project").click()
        page.locator(".finding-row").first.wait_for()
        page.locator("#hdr-project").get_by_text("Demo corridor").wait_for()
        self.assertIn("critical", page.locator(".finding-row").first.inner_text().lower())
        page.locator(".finding-row").first.click()
        page.locator("#card").get_by_text(LABEL).first.wait_for()
        page.get_by_role("link", name="Agreement").click()
        page.locator("table.matrix").wait_for()
        self.assertGreater(page.locator("td.mx-differs").count(), 0)
        page.goto(f"{base}/#/coverage/{self.run_id}")
        page.get_by_role("heading", name="Coverage").wait_for()
        page.goto(base + "/#/login")
        page.fill("#u", "judge1"); page.fill("#p", PW)
        page.get_by_role("button", name="Sign in").last.click()
        page.locator("#hdr-user").get_by_text("judge1").wait_for()
        page.wait_for_url("**/#/projects")                  # the login handler's own redirect, before we move on
        page.locator("main").get_by_role("heading").first.wait_for()
        page.goto(f"{base}/#/findings/{self.run_id}")
        page.locator(".finding-row").first.click()
        page.locator("#card").get_by_role("button", name="Accept").first.click()
        back = page.get_by_role("button", name="Back to the list")   # phone: the list and the finding are two screens
        if back.is_visible():
            back.click()
        page.locator(".finding-row").first.get_by_text("Accepted by judge1").wait_for()
        r = page.request.get(f"{base}/api/runs/{self.run_id}/export/docx")
        self.assertEqual(r.status, 200)
        self.assertGreater(len(r.body()), 1000)
        self.assertEqual(errors, [], f"JS errors at {width}x{height}")
        ctx.close()

    def test_judge_path_laptop_and_phone(self):
        for w, h in SIZES:
            with self.subTest(size=f"{w}x{h}"):
                self.walk(w, h)


if __name__ == "__main__":
    unittest.main()
