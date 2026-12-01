"""Profiles 2.0: starter templates, one-click activation, Flash wear guard, undo, detection."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from d10_configurator.hid_win32 import DevicePresence  # noqa: E402
from d10_configurator.protocol import CMD_SAVE_FLASH  # noqa: E402
from d10_configurator.server import StudioStateManager, VerificationMismatchError  # noqa: E402
from d10_configurator.session import ControllerSession  # noqa: E402
from d10_configurator.templates import TEMPLATES  # noqa: E402
from test_session import FakeHotplugTransport  # noqa: E402


class Profiles2Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.transports: list[FakeHotplugTransport] = []

        def make_tr(path: str) -> FakeHotplugTransport:
            tr = FakeHotplugTransport(path)
            self.transports.append(tr)
            return tr

        root = pathlib.Path(self.tmp.name)
        self.mgr = StudioStateManager(
            session=ControllerSession(
                scan_fn=lambda: DevicePresence(mode="dinput", mi02_path="fake", usb_instances=["D10"]),
                transport_factory=make_tr,
                backups_dir=root / "backups",
            ),
            logs_dir=root / "logs",
        )
        self.mgr.reconnect()

    def tearDown(self) -> None:
        self.mgr.stop()
        self.tmp.cleanup()

    def _flash_writes(self, fn) -> int:
        tr = self.transports[-1]
        start = len(tr.tx_packets)
        fn()
        return sum(1 for p in tr.tx_packets[start:] if p[2] == CMD_SAVE_FLASH)

    def _id(self, name: str) -> str:
        return next(p["id"] for p in self.mgr.list_profiles()["profiles"] if p["name"] == name)

    def test_templates_are_seeded_once(self) -> None:
        names = sorted(p["name"] for p in self.mgr.list_profiles()["profiles"])
        self.assertEqual(names, sorted(t.name for t in TEMPLATES))
        for p in self.mgr.list_profiles()["profiles"]:
            self.mgr.delete_named_profile(p["id"])
        self.assertEqual(self.mgr.list_profiles()["profiles"], [], "deleted templates must not come back")

    def test_template_catalog_values(self) -> None:
        tpls = {t["key"]: t for t in self.mgr.list_templates()["templates"]}
        self.assertEqual(set(tpls), {"normal", "fps", "racing", "platform"})
        fps = tpls["fps"]["profile"]
        self.assertEqual((fps["left_trigger"]["min_deadzone"], fps["left_trigger"]["max_limit"]), (2, 35))
        self.assertEqual(fps["remaps"]["1"], 0xA0)

    def test_activate_writes_flash_once_and_is_detected(self) -> None:
        fps = self._id("FPS competitivo")
        res: dict = {}
        self.assertEqual(self._flash_writes(lambda: res.update(self.mgr.activate_profile(fps))), 1)
        self.assertTrue(res["flash_written"])
        self.assertEqual(res["profiles_state"]["active_id"], fps)
        self.assertEqual(self.mgr.list_profiles()["active_id"], fps)
        self.assertEqual(self.mgr.snapshot()["profile"]["left_trigger"]["max_limit"], 35)

        # Same profile again on the same connection: nothing to write, no Flash wear.
        self.assertEqual(self._flash_writes(lambda: res.update(self.mgr.activate_profile(fps))), 0)
        self.assertFalse(res["flash_written"])

    def test_flash_guard_resets_after_reconnect(self) -> None:
        fps = self._id("FPS competitivo")
        self.mgr.activate_profile(fps)
        self.mgr.reconnect()  # the controller may have been changed elsewhere meanwhile
        self.assertEqual(self._flash_writes(lambda: self.mgr.activate_profile(fps)), 1)

    def test_undo_restores_previous_settings(self) -> None:
        before = self.mgr.snapshot()["profile"]["left_trigger"]["max_limit"]
        self.mgr.activate_profile(self._id("FPS competitivo"))
        self.assertTrue(self.mgr.list_profiles()["can_undo"])
        res = self.mgr.undo_activation()
        self.assertTrue(res["undone"])
        self.assertEqual(self.mgr.snapshot()["profile"]["left_trigger"]["max_limit"], before)
        self.assertFalse(self.mgr.list_profiles()["can_undo"])
        with self.assertRaises(ValueError):
            self.mgr.undo_activation()

    def test_custom_settings_are_not_reported_as_a_profile(self) -> None:
        self.mgr.activate_profile(self._id("Carreras"))
        prof = self.mgr.snapshot()["profile"]
        prof["rumble"]["left"] = 13
        self.mgr.save_flash(prof)
        self.assertIsNone(self.mgr.list_profiles()["active_id"])

    def test_save_flash_updates_the_edited_profile(self) -> None:
        pid = self._id("Plataformas")
        prof = self.mgr.get_named_profile(pid)["profile"]
        prof["rumble"]["right"] = 22
        snap = self.mgr.save_flash(prof, profile_id=pid)
        self.assertEqual(snap["saved_profile"]["id"], pid)
        self.assertEqual(self.mgr.get_named_profile(pid)["profile"]["rumble"]["right"], 22)
        self.assertEqual(self.mgr.list_profiles()["active_id"], pid)
        again = self.mgr.save_flash(prof, profile_id=pid)
        self.assertFalse(again["flash_written"])

    def test_rename_and_duplicate(self) -> None:
        pid = self._id("Normal")
        self.mgr.activate_profile(pid)
        renamed = self.mgr.rename_named_profile(pid, "Diario", "⭐")["renamed"]
        self.assertEqual((renamed["name"], renamed["icon"]), ("Diario", "⭐"))
        self.assertEqual(self.mgr.list_profiles()["active_id"], renamed["id"])
        with self.assertRaises(ValueError):
            self.mgr.rename_named_profile(renamed["id"], "Carreras")
        copy = self.mgr.duplicate_named_profile(renamed["id"])["created"]
        self.assertEqual(copy["name"], "Diario (copia)")
        self.assertEqual(copy["icon"], "⭐")

    def test_failed_verification_does_not_touch_flash(self) -> None:
        pid = self._id("FPS competitivo")
        original = self.mgr._verify_ram_against
        self.mgr._verify_ram_against = lambda prof: {"ok": False, "diffs": [{"section": "rgb"}], "skipped": [], "error": None}
        try:
            with self.assertRaises(VerificationMismatchError):
                self.assertEqual(self._flash_writes(lambda: self.mgr.activate_profile(pid)), 0)
        finally:
            self.mgr._verify_ram_against = original
        tr = self.transports[-1]
        self.assertNotIn(CMD_SAVE_FLASH, [p[2] for p in tr.tx_packets[-20:]])


if __name__ == "__main__":
    unittest.main()
