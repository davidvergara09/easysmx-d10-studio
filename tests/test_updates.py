"""Update check scheduling/comparison and persistent settings (no network access)."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.settings import SettingsStore  # noqa: E402
from d10_configurator.updates import (  # noqa: E402
    CHECK_INTERVAL_S,
    build_status,
    check_if_due,
    parse_version,
    release_url,
)

T0 = 1_800_000_000.0  # any realistic epoch time, far past the first interval


class UpdateLogicTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = SettingsStore(pathlib.Path(self.tmp.name) / "settings.json")
        self.calls = 0

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fetch(self, version: str = "1.2.0"):
        def fn() -> str:
            self.calls += 1
            return version
        return fn

    def test_version_comparison_and_urls(self) -> None:
        self.assertGreater(parse_version("v1.10.0"), parse_version("1.9.9"))
        self.assertTrue(build_status("1.1.3", "1.2.0", True, 0)["newer"])
        self.assertFalse(build_status("1.2.0", "1.2.0", True, 0)["newer"])
        self.assertFalse(build_status("1.3.0", "1.2.0", True, 0)["newer"])
        self.assertTrue(release_url("1.2.0").endswith("/releases/tag/v1.2.0"))
        with self.assertRaises(ValueError):
            release_url("1.2.0/../../evil")

    def test_checks_once_per_interval_and_caches_result(self) -> None:
        st = check_if_due("1.1.3", self.settings, fetch=self._fetch(), now=T0)
        self.assertTrue(st["newer"])
        self.assertEqual(self.calls, 1)
        st = check_if_due("1.1.3", self.settings, fetch=self._fetch(), now=T0 + 60)
        self.assertEqual(self.calls, 1, "must not hit the network again within the interval")
        self.assertEqual(st["latest"], "1.2.0")
        check_if_due("1.1.3", self.settings, fetch=self._fetch(), now=T0 + CHECK_INTERVAL_S + 1)
        self.assertEqual(self.calls, 2)

    def test_disabled_never_fetches_unless_forced(self) -> None:
        self.settings.update(update_check=False)
        st = check_if_due("1.1.3", self.settings, fetch=self._fetch(), now=10**9)
        self.assertEqual(self.calls, 0)
        self.assertFalse(st["enabled"])
        check_if_due("1.1.3", self.settings, fetch=self._fetch(), now=10**9, force=True)
        self.assertEqual(self.calls, 1)

    def test_network_errors_are_reported_not_raised(self) -> None:
        def boom() -> str:
            raise OSError("host blocked")

        st = check_if_due("1.1.3", self.settings, fetch=boom, now=T0)
        self.assertIn("host blocked", st["error"])
        self.assertFalse(st["newer"])


class SettingsStoreTests(unittest.TestCase):
    def test_persists_and_validates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "settings.json"
            store = SettingsStore(path)
            self.assertEqual(store.public(), {"update_check": True, "language": None, "ui_mode": "simple", "onboarding_done": False})
            store.update(update_check=False, language="en", ui_mode="advanced")
            self.assertEqual(
                SettingsStore(path).public(),
                {"update_check": False, "language": "en", "ui_mode": "advanced", "onboarding_done": False},
            )
            with self.assertRaises(ValueError):
                store.update(language="fr")
            with self.assertRaises(ValueError):
                store.update(update_check="yes")
            with self.assertRaises(ValueError):
                store.update(ui_mode="expert")

    def test_corrupt_file_falls_back_to_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "settings.json"
            path.write_text(
                json.dumps({"update_check": "maybe", "language": "xx", "ui_mode": "pro"}), encoding="utf-8"
            )
            self.assertEqual(
                SettingsStore(path).public(), {"update_check": True, "language": None, "ui_mode": "simple", "onboarding_done": False}
            )


if __name__ == "__main__":
    unittest.main()
