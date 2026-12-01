"""Unit tests for --demo mode, DemoTransport stateful RAM/Flash, and rollback."""

from __future__ import annotations

import ctypes
import http.client
import json
import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.demo import (  # noqa: E402
    DemoFlashStore,
    DemoTransport,
    demo_scan,
    encode_telemetry,
    make_demo_transport_factory,
)
from d10_configurator.desktop import create_demo_state  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    BackButtonMacro,
    ControllerProfile,
    D10Client,
    FORBIDDEN_OTA_CMD,
    FORBIDDEN_OTA_SUB,
    MacroStep,
    REPORT_ID_OUT,
    REPORT_SIZE,
    SafetyError,
    TelemetrySample,
    decode_telemetry,
)
from d10_configurator.server import StudioHTTPServer  # noqa: E402
from d10_configurator.session import ControllerSession  # noqa: E402


class DemoModeTests(unittest.TestCase):
    def test_connect_apply_ram_save_flash_and_reconnect_flash_persistence(self) -> None:
        store = DemoFlashStore()
        factory = make_demo_transport_factory(flash_store=store, emit_telemetry=False)
        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=demo_scan,
                transport_factory=factory,
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            try:
                pres, prof, err = sess.scan_and_connect(read_profile=True)
                self.assertIsNone(err)
                self.assertEqual(pres.mode, "dinput")
                self.assertEqual(pres.mi02_path, "demo")
                self.assertEqual(pres.usb_instances, ["DEMO\\VID_11C0&PID_5505"])
                self.assertIsNotNone(prof)

                # Commit p1 to Flash
                p1 = ControllerProfile()
                p1.rgb.mode = 0
                p1.rgb.r, p1.rgb.g, p1.rgb.b = (12, 200, 99)
                p1.left_stick.inner_deadzone = 15
                p1.macros[0x01] = BackButtonMacro(
                    button_code=0x01,
                    trigger_mode=2,
                    steps=[MacroStep(buttons=[0xA0, 0xA1], hold_ms=40, wait_ms=60)],
                )
                sess.apply_profile(p1, save_flash=True)

                # Modify p2 in RAM only (not Flash)
                p2 = ControllerProfile.from_json(p1.to_json())
                p2.left_stick.inner_deadzone = 25
                sess.apply_profile(p2, save_flash=False)
                ram_read = sess.run_cmd(lambda c: c.read_profile())
                self.assertEqual(ram_read.left_stick.inner_deadzone, 25)
            finally:
                sess.disconnect()

            # Reconnect on fresh DemoTransport: Flash (15) must persist, RAM-only (25) must NOT
            sess2 = ControllerSession(
                scan_fn=demo_scan,
                transport_factory=make_demo_transport_factory(flash_store=store, emit_telemetry=False),
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            try:
                _, prof2, err2 = sess2.scan_and_connect(read_profile=True)
                self.assertIsNone(err2)
                assert prof2 is not None
                self.assertEqual(prof2.left_stick.inner_deadzone, 15)
                self.assertEqual(prof2.rgb.mode, 0)
                self.assertEqual((prof2.rgb.r, prof2.rgb.g, prof2.rgb.b), (12, 200, 99))
                self.assertEqual(prof2.macros[0x01].trigger_mode, 2)
                self.assertEqual(prof2.macros[0x01].steps[0].buttons, [0xA0, 0xA1])
            finally:
                sess2.disconnect()

    def test_demo_fail_after_triggers_rollback_and_recovers_cleanly(self) -> None:
        store = DemoFlashStore()
        with tempfile.TemporaryDirectory() as tmp:
            # First write baseline deadzone=14 into Flash
            s1 = ControllerSession(
                scan_fn=demo_scan,
                transport_factory=make_demo_transport_factory(flash_store=store, emit_telemetry=False),
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            s1.scan_and_connect(read_profile=True)
            baseline = ControllerProfile()
            baseline.left_stick.inner_deadzone = 14
            s1.apply_profile(baseline, save_flash=True)
            s1.disconnect()

            # Arm fail_after_packets=11 (6 init reads + 5 writes -> crashes mid-apply)
            s2 = ControllerSession(
                scan_fn=demo_scan,
                transport_factory=make_demo_transport_factory(
                    flash_store=store,
                    fail_after_packets=11,
                    emit_telemetry=False,
                ),
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            try:
                _, _, err = s2.scan_and_connect(read_profile=True)
                self.assertIsNone(err)
                target = ControllerProfile()
                target.left_stick.inner_deadzone = 33
                with self.assertRaises(RuntimeError) as ctx:
                    s2.apply_profile(target, save_flash=True)
                self.assertIn("Rollback en RAM exitoso", str(ctx.exception))
                final_prof = s2.run_cmd(lambda c: c.read_profile())
                self.assertEqual(final_prof.left_stick.inner_deadzone, 14)

                # Direct transport test: packet N raises DeviceDisconnectedError
                tr_direct = DemoTransport("demo", fail_after_packets=2, emit_telemetry=False)
                c_dir = D10Client(tr_direct)
                c_dir.read_status()  # tx #1 ok
                with self.assertRaises(Exception) as exc_dir:
                    c_dir.read_info()  # tx #2 raises DeviceDisconnectedError
                self.assertIn("demo-fail-after", str(exc_dir.exception).lower())
            finally:
                s2.disconnect()

    def test_encode_telemetry_roundtrip_and_anti_ota_guard_in_demo(self) -> None:
        sample = TelemetrySample(
            buttons_byte4=0x5A,
            buttons_byte5=0x13,
            buttons_byte6=0x03,
            lx=42,
            ly=210,
            rx=128,
            ry=255,
            lt=177,
            rt=9,
            imu_raw=(-1200, 4096, 16384, -350, 210, -5),
        )
        pkt = encode_telemetry(sample)
        self.assertEqual(len(pkt), REPORT_SIZE)
        decoded = decode_telemetry(pkt)
        self.assertEqual(decoded, sample)

        tr = DemoTransport("demo", emit_telemetry=True)
        try:
            # Verify generated synthetic ~60Hz telemetry decodes cleanly
            rep = tr.read_report(timeout_ms=50)
            self.assertIsNotNone(rep)
            self.assertIsNotNone(decode_telemetry(rep))  # type: ignore[arg-type]

            # Verify OTA packet still triggers SafetyError
            bad_ota = bytearray(REPORT_SIZE)
            bad_ota[0] = REPORT_ID_OUT
            bad_ota[1] = 4
            bad_ota[2] = FORBIDDEN_OTA_CMD
            bad_ota[3] = FORBIDDEN_OTA_SUB
            with self.assertRaises(SafetyError):
                tr.write_report(bytes(bad_ota))
        finally:
            tr.close()

    def test_demo_factory_reset_and_zero_windll_non_tmp_usage(self) -> None:
        orig_windll = getattr(ctypes, "windll", None)
        state = None
        cleanup = None
        srv = None
        # Ensure --demo runs smoothly even if windll is completely absent (Linux/macOS simulation)
        if hasattr(ctypes, "windll"):
            delattr(ctypes, "windll")
        try:
            state, cleanup = create_demo_state(emit_telemetry=False)
            state.start()
            srv = StudioHTTPServer(state=state, auth_token="demo-token")
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()

            # Wait briefly for background demo connect
            port = srv.server_address[1]
            snap = {}
            for _ in range(30):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                conn.request("GET", "/api/state", headers={"X-Studio-Token": "demo-token"})
                resp = conn.getresponse()
                snap = json.loads(resp.read().decode("utf-8"))
                conn.close()
                if snap.get("connected"):
                    break
                threading.Event().wait(0.05)

            self.assertTrue(snap["demo"])
            self.assertTrue(snap["connected"])

            # Verify backups and logs reside strictly under system temp directory
            tmp_root = pathlib.Path(tempfile.gettempdir()).resolve()
            self.assertTrue(str(state.log_path.resolve()).startswith(str(tmp_root)))
            self.assertTrue(
                str(state.session.backup_manager.backups_dir.resolve()).startswith(str(tmp_root))
            )

            # Edit & factory reset through DemoTransport
            custom = snap["profile"]
            custom["left_stick"]["inner_deadzone"] = 22
            snap2 = state.save_flash(custom)
            self.assertEqual(snap2["profile"]["left_stick"]["inner_deadzone"], 22)
            self.assertTrue(snap2["verification"]["ok"])

            # Sanctioned factory reset via state restores 10
            reset_snap = state.factory_reset()
            self.assertEqual(reset_snap["profile"]["left_stick"]["inner_deadzone"], 10)
        finally:
            if srv is not None:
                srv.shutdown()
                srv.server_close()
            if cleanup is not None:
                cleanup()
            if orig_windll is not None:
                ctypes.windll = orig_windll


if __name__ == "__main__":
    unittest.main()
