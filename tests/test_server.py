"""Unit tests for local StudioHTTPServer API and StudioStateManager."""

from __future__ import annotations

import json
import pathlib
import sys
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.hid_win32 import DevicePresence  # noqa: E402
from d10_configurator.protocol import CMD_SAVE_FLASH  # noqa: E402
from d10_configurator.server import StudioHTTPServer, StudioStateManager  # noqa: E402
from d10_configurator.session import ControllerSession  # noqa: E402
from test_session import FakeHotplugTransport  # noqa: E402


class StudioServerTests(unittest.TestCase):
    def test_state_draft_apply_and_save_flash_over_http(self) -> None:
        transports: list[FakeHotplugTransport] = []

        def fake_scan() -> DevicePresence:
            return DevicePresence(mode="dinput", mi02_path="fake_mi02", usb_instances=["USB\\VID_11C0&PID_5505"])

        def make_tr(path: str) -> FakeHotplugTransport:
            tr = FakeHotplugTransport(path)
            transports.append(tr)
            return tr

        mgr = StudioStateManager(session=ControllerSession(scan_fn=fake_scan, transport_factory=make_tr))
        srv = StudioHTTPServer(state=mgr, auth_token="test")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            # 1. Reconnect via HTTP POST
            req = urllib.request.Request(f"{base}/api/reconnect", data=b"{}", method="POST")
            with urllib.request.urlopen(req, timeout=3) as resp:
                snap = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(snap["connected"])
            self.assertEqual(snap["mode"], "dinput")
            self.assertEqual(len(snap["catalog"]["standard_buttons"]), 16)

            # 2. Preview RGB, M1 single remap, M2 macro, Turbo & modify sticks, then Save to Flash
            prof = snap["profile"]
            self.assertIn("160", prof["remaps"])
            self.assertIn("1", prof["macros"])
            self.assertIn("160", prof["turbos"])
            prof["remaps"]["1"] = 160  # M1 -> A (numeric Web UI code)
            prof["macros"]["1"] = {"trigger_mode": 1, "steps": []}
            prof["remaps"]["160"] = 161  # A -> B
            prof["macros"]["2"] = {
                "button_code": 2,
                "trigger_mode": 0,
                "steps": [{"buttons": [160, 162], "hold_ms": 30, "wait_ms": 10}],
            }
            prof["turbos"]["160"] = {"mode": 1, "rate_hz": 18}
            prof["rgb"] = {"enabled": True, "mode": 2, "brightness": 85, "speed": 25, "r": 0, "g": 115, "b": 255, "has_color": False}
            prof["left_stick"]["inner_deadzone"] = 12
            req_save = urllib.request.Request(
                f"{base}/api/save_flash",
                data=json.dumps({"profile": prof}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_save, timeout=5) as resp:
                after = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(after["dirty_ram"])
            self.assertFalse(after["dirty_flash"])
            self.assertEqual(transports[-1].tx_packets[-1][2], CMD_SAVE_FLASH)
            self.assertEqual(after["profile"]["remaps"]["1"], 160)
            self.assertEqual(after["profile"]["macros"]["2"]["steps"][0]["buttons"], [160, 162])
            self.assertEqual(after["profile"]["turbos"]["160"], {"mode": 1, "rate_hz": 18})

            # 2b. Import accepts both named v1 JSON ("M1": "A") and numeric web_v1 JSON
            req_imp = urllib.request.Request(
                f"{base}/api/validate_import",
                data=json.dumps({"remaps": {"M1": "X"}, "macros": {"M2": {"button": "M2", "trigger_mode": 2, "steps": [{"buttons": ["A", "B"], "hold_ms": 40, "wait_ms": 20}]}}}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_imp, timeout=3) as resp:
                imp = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(imp["profile"]["remaps"]["1"], 162)
            self.assertEqual(imp["profile"]["macros"]["2"]["steps"][0]["buttons"], [160, 161])

            # 3. Telemetry poll works cleanly
            with urllib.request.urlopen(f"{base}/api/telemetry?after=-1", timeout=3) as resp:
                tel = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(tel["connected"])
        finally:
            mgr.stop()
            srv.shutdown()
            srv.server_close()

    def test_edge_profile_disables_implicit_signin(self) -> None:
        import tempfile
        from pathlib import Path
        from d10_configurator.desktop import _build_edge_app_cmd, _prepare_edge_profile

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp)
            _prepare_edge_profile(pdir)
            self.assertTrue((pdir / "First Run").is_file())
            prefs = json.loads((pdir / "Default" / "Preferences").read_text(encoding="utf-8"))
            self.assertFalse(prefs["signin"]["allowed"])
            cmd = _build_edge_app_cmd("msedge.exe", tmp, "http://127.0.0.1:12345/")
            joined = " ".join(cmd)
            self.assertIn("--disable-sync", joined)
            self.assertIn("msImplicitSignin", joined)

    def test_malformed_json_and_invalid_field_types_return_400(self) -> None:
        def fake_scan() -> DevicePresence:
            return DevicePresence(mode="disconnected")

        mgr = StudioStateManager(session=ControllerSession(scan_fn=fake_scan, transport_factory=FakeHotplugTransport))
        srv = StudioHTTPServer(state=mgr, auth_token="test")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def post_expect_400(path: str, payload: object) -> None:
            req = urllib.request.Request(
                f"{base}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(ctx.exception.code, 400)
            ctx.exception.close()

        try:
            post_expect_400("/api/draft", [1, 2, 3])
            post_expect_400("/api/draft", {"profile": "not-a-dict"})
            post_expect_400("/api/apply_ram", {})
            post_expect_400("/api/save_flash", {"profile": None})
            post_expect_400("/api/test_rumble", {"left": None, "right": 50})
            post_expect_400("/api/test_rumble", {"left": True, "right": 50})
            post_expect_400("/api/preview_rgb", {"brightness": None})
            post_expect_400("/api/validate_import", ["bad"])
        finally:
            mgr.stop()
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
