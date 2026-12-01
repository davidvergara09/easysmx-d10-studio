"""Unit tests for post-write profile verification and RAM-before-Flash safety."""

from __future__ import annotations

import http.client
import json
import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.demo import DemoTransport  # noqa: E402
from d10_configurator.hid_win32 import DevicePresence  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    BackButtonMacro,
    CMD_SAVE_FLASH,
    CMD_SET_TURBO,
    ControllerProfile,
    MacroStep,
    StickConfig,
    TriggerConfig,
)
from d10_configurator.server import StudioHTTPServer, StudioStateManager  # noqa: E402
from d10_configurator.session import ControllerSession  # noqa: E402
from d10_configurator.verify import (  # noqa: E402
    compare_profiles,
    normalize_for_compare,
    skipped_fields_for,
)


class _SelectiveBrokenRamTransport(DemoTransport):
    """Simulates a firmware glitch where CMD_SET_TURBO silently fails to apply in RAM."""

    def __init__(self, path: str = "buggy", **kwargs) -> None:
        super().__init__(path=path, emit_telemetry=False, **kwargs)
        self.fail_read_after_writes = False
        self._wrote_anything = False

    def write_report(self, packet64: bytes) -> None:
        cmd = packet64[2]
        if cmd == CMD_SET_TURBO:
            # Ack without mutating RAM turbo state
            self.tx_packets.append(packet64)
            seq = packet64[packet64[1]]
            self._ack(cmd, seq)
            self._wrote_anything = True
            return
        if cmd in (0x3D, 0x3A, 0x3F, 0x39, 0x85, 0x35, 0x4B, 0x4C):
            self._wrote_anything = True
        if self.fail_read_after_writes and self._wrote_anything and cmd in (0x4A, 0x77, 0x50, 0x79):
            raise OSError("Error de lectura tras aplicar")
        super().write_report(packet64)


class VerifyTests(unittest.TestCase):
    def test_identical_profile_has_no_diffs(self) -> None:
        p = ControllerProfile()
        p.rgb.mode = 0
        p.rgb.r, p.rgb.g, p.rgb.b = (10, 20, 30)
        self.assertEqual(compare_profiles(p, p), [])

    def test_skipped_fields_and_macro_remap_precedence_produce_no_false_positives(self) -> None:
        exp = ControllerProfile()
        exp.stick_swap_mode = 1
        exp.gyro_raw = (1, 2, 3)
        exp.left_stick.curve_type = 5
        exp.right_trigger.curve_type = 9
        exp.remaps[0x01] = 0xA0  # Ignored when M1 macro is active
        exp.macros[0x01] = BackButtonMacro(
            button_code=0x01,
            trigger_mode=1,
            steps=[MacroStep(buttons=[0xA0], hold_ms=40, wait_ms=40)],
        )

        act = ControllerProfile.from_json(exp.to_json())
        act.stick_swap_mode = 0
        act.gyro_raw = (9, 9, 9)
        act.left_stick.curve_type = 2
        act.right_trigger.curve_type = 2
        act.remaps[0x01] = 0xA3

        self.assertEqual(compare_profiles(exp, act), [])
        sk = skipped_fields_for(exp)
        self.assertIn("stick_swap_mode", sk)
        self.assertIn("gyro_raw", sk)
        self.assertTrue(any("remaps.M1" in item for item in sk))

    def test_stick_and_trigger_clamps_normalized_cleanly(self) -> None:
        exp = ControllerProfile()
        exp.left_stick = StickConfig(inner_deadzone=45, outer_limit=50)
        exp.right_trigger = TriggerConfig(min_deadzone=30, max_limit=20)
        act = ControllerProfile()
        act.left_stick = StickConfig(inner_deadzone=45, outer_limit=55)
        act.right_trigger = TriggerConfig(min_deadzone=30, max_limit=35)

        norm = normalize_for_compare(exp)
        self.assertEqual(norm.left_stick.outer_limit, 55)
        self.assertEqual(norm.right_trigger.max_limit, 35)
        self.assertEqual(compare_profiles(exp, act), [])

    def test_rgb_mode2_ignores_color_while_mode0_reports_diff(self) -> None:
        exp = ControllerProfile()
        exp.rgb.mode = 2
        exp.rgb.r, exp.rgb.g, exp.rgb.b = (255, 0, 0)
        act = ControllerProfile()
        act.rgb.mode = 2
        act.rgb.r, act.rgb.g, act.rgb.b = (0, 115, 255)
        self.assertEqual(compare_profiles(exp, act), [])

        exp.rgb.mode = 0
        act.rgb.mode = 0
        diffs = compare_profiles(exp, act)
        fields = {(d.section, d.field) for d in diffs}
        self.assertIn(("rgb", "r"), fields)
        self.assertIn(("rgb", "b"), fields)

    def test_apply_ram_read_error_sets_verification_ok_none_without_failing(self) -> None:
        tr = _SelectiveBrokenRamTransport()
        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=lambda: DevicePresence(mode="dinput", mi02_path="buggy", usb_instances=["USB\\VID_11C0&PID_5505"]),
                transport_factory=lambda _p: tr,
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            mgr = StudioStateManager(session=sess, logs_dir=pathlib.Path(tmp) / "logs")
            try:
                mgr.reconnect()
                tr.fail_read_after_writes = True
                prof = mgr.snapshot()["profile"]
                # Change something: identical profiles produce no writes (diff-only apply).
                prof["rumble"]["left"] = 40 if prof["rumble"]["left"] != 40 else 60
                snap = mgr.apply_ram(prof)
                self.assertIsNone(snap["verification"]["ok"])
                self.assertTrue(snap["verification"]["error"])
            finally:
                mgr.stop()

    def test_save_flash_aborts_on_diff_with_409_and_force_overrides(self) -> None:
        transports: list[_SelectiveBrokenRamTransport] = []

        def make_tr(path: str) -> _SelectiveBrokenRamTransport:
            t = _SelectiveBrokenRamTransport(path)
            transports.append(t)
            return t

        with tempfile.TemporaryDirectory() as tmp:
            mgr = StudioStateManager(
                session=ControllerSession(
                    scan_fn=lambda: DevicePresence(mode="dinput", mi02_path="buggy", usb_instances=["USB\\VID_11C0&PID_5505"]),
                    transport_factory=make_tr,
                    backups_dir=pathlib.Path(tmp) / "backups",
                ),
                logs_dir=pathlib.Path(tmp) / "logs",
            )
            mgr.reconnect()
            srv = StudioHTTPServer(state=mgr, auth_token="verify-tok")
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            port = srv.server_address[1]
            try:
                snap = mgr.snapshot()
                prof = snap["profile"]
                prof["turbos"]["160"] = {"mode": 1, "rate_hz": 25}

                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                conn.request(
                    "POST",
                    "/api/save_flash",
                    body=json.dumps({"profile": prof}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Studio-Token": "verify-tok"},
                )
                resp = conn.getresponse()
                body = json.loads(resp.read().decode("utf-8"))
                conn.close()

                # Must abort with 409 Conflict and NOT emit CMD_SAVE_FLASH
                self.assertEqual(resp.status, 409)
                self.assertIn("diferencias", body["error"].lower())
                self.assertFalse(body["verification"]["ok"])
                self.assertTrue(len(body["verification"]["diffs"]) >= 1)
                self.assertNotIn(CMD_SAVE_FLASH, [p[2] for p in transports[-1].tx_packets])
                self.assertTrue(mgr.dirty_flash)

                # Retry with force=true -> commits CMD_SAVE_FLASH cleanly
                conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                conn2.request(
                    "POST",
                    "/api/save_flash",
                    body=json.dumps({"profile": prof, "force": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "X-Studio-Token": "verify-tok"},
                )
                resp2 = conn2.getresponse()
                resp2.read()
                conn2.close()
                self.assertEqual(resp2.status, 200)
                self.assertEqual(transports[-1].tx_packets[-1][2], CMD_SAVE_FLASH)
            finally:
                srv.shutdown()
                srv.server_close()
                mgr.stop()


if __name__ == "__main__":
    unittest.main()
