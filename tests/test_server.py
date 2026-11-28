"""Unit tests for local StudioHTTPServer API and StudioStateManager."""

from __future__ import annotations

import json
import pathlib
import sys
import threading
import unittest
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

            # 2. Preview RGB & modify sticks in profile, then Save to Flash
            prof = snap["profile"]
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


if __name__ == "__main__":
    unittest.main()
