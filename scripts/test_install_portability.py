#!/usr/bin/env python3
"""Exercise the configuration installer in an isolated temporary home."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

INSTALLER = Path(__file__).resolve().parents[1] / "install.py"


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.repository = base / "repository"
        self.repository.mkdir()
        shutil.copyfile(INSTALLER, self.repository / "install.py")
        (self.repository / "first").write_text("first configuration\n")
        (self.repository / "second").write_text("second configuration\n")
        (self.repository / "links.json").write_text(
            json.dumps([["first", "config", "app/first"], ["second", "home", "second"]])
        )
        self.home = base / "home"
        self.home.mkdir()
        self.first = self.home / ".config/app/first"
        self.second = self.home / "second"

    def run_installer(self):
        return subprocess.run(
            [sys.executable, self.repository / "install.py", "--home-dir", self.home],
            capture_output=True,
            text=True,
            check=False,
        )

    def assert_preflight_failure(self, diagnostic):
        result = self.run_installer()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn(diagnostic, result.stderr)
        self.assertFalse((self.home / ".config").exists())

    def test_conflicting_file_blocks_earlier_links(self):
        self.second.write_text("personal configuration\n")
        self.assert_preflight_failure("Refusing to overwrite different content")
        self.assertEqual(self.second.read_text(), "personal configuration\n")

    def test_unrelated_symlink_blocks_earlier_links(self):
        self.second.symlink_to(self.repository / "first")
        self.assert_preflight_failure("Refusing to replace another symlink")
        self.assertEqual(self.second.readlink(), self.repository / "first")

    def test_identical_file_and_equivalent_relative_symlink(self):
        self.first.parent.mkdir(parents=True)
        self.first.write_bytes((self.repository / "first").read_bytes())
        existing_target = Path("../repository/second")
        self.second.symlink_to(existing_target)

        result = self.run_installer()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.first.readlink(), self.repository / "first")
        self.assertEqual(self.second.readlink(), existing_target)
        self.assertFalse(self.first.with_name("first.config-restore-link").exists())

        repeated = self.run_installer()
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertEqual(repeated.stdout, "Configuration links are connected.\n")
        self.assertEqual(self.second.readlink(), existing_target)


if __name__ == "__main__":
    unittest.main()
