"""Release hygiene: changelog notes and build metadata stay in sync with __version__."""

from __future__ import annotations

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import build_exe  # noqa: E402
from d10_configurator import __version__  # noqa: E402
from release_notes import extract_section  # noqa: E402


class ReleaseHygieneTests(unittest.TestCase):
    def test_changelog_has_notes_for_current_version(self) -> None:
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        notes = extract_section(text, __version__)
        self.assertIn("###", notes)
        self.assertNotIn(f"## [{__version__}]", notes)

    def test_extract_section_stops_at_next_version_and_rejects_missing(self) -> None:
        text = (
            "# Changelog\n\n## [2.0.0] - 2030-01-01\n\n### Added\n- New\n\n"
            "## [1.0.0] - 2029-01-01\n\n### Fixed\n- Old\n\n"
            "[2.0.0]: https://example.invalid\n"
        )
        self.assertEqual(extract_section(text, "v2.0.0"), "### Added\n- New\n")
        self.assertEqual(extract_section(text, "1.0.0"), "### Fixed\n- Old\n")
        with self.assertRaises(ValueError):
            extract_section(text, "3.0.0")

    def test_build_metadata_uses_package_version(self) -> None:
        self.assertEqual(build_exe.read_version(), __version__)
        info = build_exe.version_info_text(__version__)
        self.assertIn(f"StringStruct('ProductVersion', '{__version__}')", info)
        self.assertTrue(build_exe.ICON.is_file(), "assets/icon.ico is missing")


if __name__ == "__main__":
    unittest.main()
