import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import initialize as setup


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "demo"
        self.profile = self.home / "profile.json"
        self.daily = self.home / "vault" / "01_daily"

    def test_interactive(self):
        result = subprocess.run([sys.executable, setup.__file__, "--home", str(self.home)],
                                input="Zöe\nArchivist\nIndex samples\nBrief\n",
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = json.loads(self.profile.read_text(encoding="utf-8"))
        self.assertEqual(saved["name"], "Zöe")
        self.assertEqual(saved["preferences"], "Brief")
        self.assertEqual({p.name for p in self.daily.parent.iterdir()}, set(setup.SECTIONS))
        if os.name == "posix":
            for path in (self.home, self.profile, self.daily):
                self.assertFalse(path.stat().st_mode & 0o077)

    def test_rerun_preserves_edits_and_repairs_folders(self):
        self.assertTrue(setup.initialize(self.home, "Sam", goal="One"))
        before = self.profile.read_bytes()
        note = self.daily / "entry.md"
        note.write_text("Keep")
        missing = self.daily.parent / "07_archive"
        missing.rmdir()
        self.assertFalse(setup.initialize(self.home, "Sam", goal="Two"))
        self.assertTrue(missing.is_dir())
        self.assertEqual(self.profile.read_bytes(), before)
        self.assertEqual(note.read_text(), "Keep")
        with self.assertRaises(ValueError):
            setup.initialize(self.home, "Other")

    def test_bad_input(self):
        for path, name in [(self.home, " "), (Path(setup.__file__).parent / "data", "Sam")]:
            with self.assertRaises(ValueError):
                setup.initialize(path, name)
        self.assertFalse(self.home.exists())

    def test_existing_data(self):
        self.home.mkdir(mode=0o700)
        self.profile.write_text("{}")
        with self.assertRaises(ValueError):
            setup.initialize(self.home, "Sam")
        self.assertEqual(self.profile.read_text(), "{}")

    @unittest.skipUnless(os.name == "posix", "POSIX permissions and symlinks")
    def test_link(self):
        setup.initialize(self.home, "Sam")
        self.daily.rmdir()
        self.daily.symlink_to(self.home)
        with self.assertRaises(ValueError):
            setup.initialize(self.home)


if __name__ == "__main__":
    unittest.main()
