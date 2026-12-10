import hashlib, sys, tempfile, unittest, zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import hygiene_check as hc  # noqa: E402


class HygieneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.sample = t / "sample"; self.sample.mkdir()
        (self.sample / "Secret Schedule Zq.pdf").write_bytes(b"%PDF-1.4 secret sample bytes")
        self.root = t / "root"; (self.root / "tests" / "fixtures").mkdir(parents=True)
        (self.root / "README.md").write_text("clean project\n")
        fx = self.root / "tests" / "fixtures" / "a.pdf"
        fx.write_bytes(b"%PDF-1.4 synthetic")
        (self.root / "tests" / "fixtures" / "MANIFEST.sha256").write_text(
            hashlib.sha256(fx.read_bytes()).hexdigest() + "  a.pdf\n")
        hc.CACHE = t / "cache.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_root(self):
        hashes, stems = hc.sample_index(self.sample)
        return hc.scan_root(self.root, hashes, stems, [])

    def test_clean_skeleton_passes(self):
        self.assertEqual(self.run_root(), [])

    def test_planted_sample_copy_fails(self):
        (self.root / "tests" / "fixtures" / "renamed.pdf").write_bytes((self.sample / "Secret Schedule Zq.pdf").read_bytes())
        probs = self.run_root()
        self.assertTrue(any(p.startswith("sample_hash") for p in probs))
        self.assertTrue(any(p.startswith("binary_not_in_manifest") for p in probs))

    def test_text_markers_fail(self):
        (self.root / "notes.md").write_text("project NH-" + hc.MARKER + "B data")
        (self.root / "x.txt").write_text("see Secret Schedule Zq page 3")
        probs = self.run_root()
        self.assertIn("contains_marker notes.md", probs)
        self.assertIn("contains_sample_name x.txt", probs)

    def test_image_payload_ignored_but_text_still_scanned(self):
        img = '<img src="data:image/png;base64,iVBOR' + hc.MARKER + 'xQ==">'
        (self.root / "report.html").write_text(img)
        self.assertEqual(self.run_root(), [])
        (self.root / "report.html").write_text(img + "<p>NH-" + hc.MARKER + "</p>")
        self.assertIn("contains_marker report.html", self.run_root())

    def test_private_skipped_in_root_but_fails_in_zip(self):
        (self.root / "private").mkdir()
        (self.root / "private" / "x.md").write_text(hc.MARKER)
        self.assertEqual(self.run_root(), [])
        z = Path(self.tmp.name) / "p.zip"
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("private/x.md", "ok")
            zf.writestr("inner.zip", b"")
        hashes, stems = hc.sample_index(self.sample)
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr("private/x.md", "ok")
        probs = hc.scan_zip(z, hashes, stems, [], set())
        self.assertTrue(any(p.startswith("forbidden_dir") for p in probs))

    def test_too_large(self):
        (self.root / "big.txt").write_bytes(b"a" * (hc.MAX_BYTES + 1))
        self.assertIn("too_large big.txt", self.run_root())


if __name__ == "__main__":
    unittest.main()
