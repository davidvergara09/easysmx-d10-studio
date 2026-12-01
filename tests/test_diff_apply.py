"""Diff-only RAM apply: only the sections that differ from the device are written."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from d10_configurator.hid_win32 import DevicePresence  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    CMD_READ_ALL_CFG,
    CMD_READ_MACROS,
    CMD_READ_REMAPS,
    CMD_READ_RGB,
    CMD_SET_MACRO,
    CMD_SET_REMAP,
    CMD_SET_RGB_MODE,
    CMD_SET_RUMBLE,
    CMD_SET_TURBO,
    BackButtonMacro,
    ControllerProfile,
    MacroStep,
)
from d10_configurator.session import ControllerSession  # noqa: E402
from d10_configurator.verify import plan_profile_writes  # noqa: E402
from test_session import FakeHotplugTransport  # noqa: E402

READ_CMDS = {CMD_READ_RGB, CMD_READ_ALL_CFG, CMD_READ_REMAPS, CMD_READ_MACROS}


def _clone(prof: ControllerProfile) -> ControllerProfile:
    return ControllerProfile.from_json(prof.to_json())


class PlanTests(unittest.TestCase):
    def test_identical_profiles_need_no_writes(self) -> None:
        prof = ControllerProfile()
        self.assertTrue(plan_profile_writes(prof, _clone(prof)).empty)

    def test_unreadable_device_means_full_write(self) -> None:
        self.assertTrue(plan_profile_writes(ControllerProfile(), None).full)

    def test_each_section_is_detected(self) -> None:
        base = ControllerProfile()
        want = _clone(base)
        want.remaps[0xA0] = 0xA1
        want.macros[0x02] = BackButtonMacro(0x02, 1, [MacroStep([0xA0], 50, 50)])
        want.rgb.brightness = 40
        want.right_trigger.max_limit = 60
        want.rumble.left = 10
        want.turbos[0xA2].mode = 1
        plan = plan_profile_writes(want, base)
        self.assertEqual(plan.remap_srcs, [0xA0])
        self.assertEqual(plan.back_buttons, [0x02])
        self.assertTrue(plan.rgb and plan.sticks_triggers and plan.rumble)
        self.assertEqual(plan.turbo_codes, [0xA2])
        self.assertFalse(plan.full)

    def test_colour_change_ignored_in_rainbow_mode(self) -> None:
        base = ControllerProfile()
        base.rgb.mode = 2
        want = _clone(base)
        want.rgb.r, want.rgb.g, want.rgb.b = 255, 0, 0
        self.assertFalse(plan_profile_writes(want, base).rgb)

    def test_back_button_remap_only_counts_without_macro(self) -> None:
        base = ControllerProfile()
        want = _clone(base)
        want.remaps[0x01] = 0xA3
        self.assertEqual(plan_profile_writes(want, base).back_buttons, [0x01])


class SessionDiffApplyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.transports: list[FakeHotplugTransport] = []

        def make_tr(path: str) -> FakeHotplugTransport:
            tr = FakeHotplugTransport(path)
            self.transports.append(tr)
            return tr

        self.sess = ControllerSession(
            scan_fn=lambda: DevicePresence(mode="dinput", mi02_path="fake", usb_instances=["D10"]),
            transport_factory=make_tr,
            backups_dir=pathlib.Path(self.tmp.name),
        )
        _pres, prof, err = self.sess.scan_and_connect(read_profile=True)
        self.assertIsNone(err)
        assert prof is not None
        self.device_profile = prof

    def tearDown(self) -> None:
        self.sess.disconnect()
        self.tmp.cleanup()

    def _write_cmds_during(self, fn) -> list[int]:
        tr = self.transports[-1]
        start = len(tr.tx_packets)
        fn()
        return [p[2] for p in tr.tx_packets[start:] if p[2] not in READ_CMDS]

    def test_unchanged_profile_sends_no_writes(self) -> None:
        cmds = self._write_cmds_during(
            lambda: self.sess.apply_profile(_clone(self.device_profile))
        )
        self.assertEqual(cmds, [])

    def test_single_change_sends_only_that_command(self) -> None:
        want = _clone(self.device_profile)
        want.rumble.left = 33 if want.rumble.left != 33 else 44
        summary: dict = {}
        cmds = self._write_cmds_during(lambda: summary.update(self.sess.apply_profile(want)))
        self.assertEqual(cmds, [CMD_SET_RUMBLE])
        self.assertEqual(summary["sections"], ["rumble"])
        self.assertFalse(summary["full"])

        # The change really reached the device: a second apply is a no-op.
        self.assertEqual(self._write_cmds_during(lambda: self.sess.apply_profile(want)), [])

    def test_full_write_rewrites_everything(self) -> None:
        cmds = self._write_cmds_during(
            lambda: self.sess.apply_profile(_clone(self.device_profile), full_write=True)
        )
        for expected in (CMD_SET_REMAP, CMD_SET_MACRO, CMD_SET_RGB_MODE, CMD_SET_RUMBLE, CMD_SET_TURBO):
            self.assertIn(expected, cmds)
        self.assertGreater(len(cmds), 30)


if __name__ == "__main__":
    unittest.main()
