"""Unit tests for local StudioHTTPServer API and StudioStateManager."""

from __future__ import annotations

import http.client
import json
import pathlib
import re
import sys
import tempfile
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

        with tempfile.TemporaryDirectory() as tmp:
            mgr = StudioStateManager(
                session=ControllerSession(
                    scan_fn=fake_scan,
                    transport_factory=make_tr,
                    backups_dir=pathlib.Path(tmp) / "backups",
                ),
                logs_dir=pathlib.Path(tmp) / "logs",
            )
            srv = StudioHTTPServer(state=mgr, auth_token="test-secret-token")
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            hdrs = {"X-Studio-Token": "test-secret-token", "Content-Type": "application/json"}
            try:
                # 0. Root index injects studio-token meta & strict security headers without requiring token
                with urllib.request.urlopen(f"{base}/", timeout=3) as resp:
                    html_doc = resp.read().decode("utf-8")
                    self.assertEqual(resp.headers.get("Cache-Control"), "no-store")
                    self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                    csp = resp.headers.get("Content-Security-Policy") or ""
                    self.assertIn("default-src 'self'", csp)
                m = re.search(r'<meta name="studio-token" content="([^"]+)"', html_doc)
                self.assertIsNotNone(m)
                assert m is not None
                token = m.group(1)
                self.assertEqual(token, "test-secret-token")

                # 1. Reconnect via HTTP POST (creates automatic backup too)
                req = urllib.request.Request(f"{base}/api/reconnect", data=b"{}", headers=hdrs, method="POST")
                with urllib.request.urlopen(req, timeout=3) as resp:
                    snap = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(snap["connected"])
                self.assertEqual(snap["mode"], "dinput")
                self.assertEqual(len(snap["catalog"]["standard_buttons"]), 16)

                # 1b. /api/backups lists the created backup and /api/restore_backup loads draft ONLY
                req_bk = urllib.request.Request(f"{base}/api/backups", headers={"X-Studio-Token": token}, method="GET")
                with urllib.request.urlopen(req_bk, timeout=3) as resp:
                    bk_list = json.loads(resp.read().decode("utf-8"))["backups"]
                self.assertEqual(len(bk_list), 1)
                bk_name = bk_list[0]["name"]
                self.assertRegex(bk_name, r"^d10_\d{8}_\d{6}\.json$")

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
                    headers=hdrs,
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

                # Restore initial backup as draft (must NOT write any HID packets)
                tx_before_restore = len(transports[-1].tx_packets)
                req_rest = urllib.request.Request(
                    f"{base}/api/restore_backup",
                    data=json.dumps({"name": bk_name}).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with urllib.request.urlopen(req_rest, timeout=3) as resp:
                    restored_snap = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(restored_snap["dirty_ram"])
                self.assertTrue(restored_snap["dirty_flash"])
                self.assertEqual(len(transports[-1].tx_packets), tx_before_restore)
                self.assertEqual(restored_snap["profile"]["remaps"]["1"], 1)

                # 2b. Import accepts both named v1 JSON ("M1": "A") and numeric web_v1 JSON
                req_imp = urllib.request.Request(
                    f"{base}/api/validate_import",
                    data=json.dumps({"remaps": {"M1": "X"}, "macros": {"M2": {"button": "M2", "trigger_mode": 2, "steps": [{"buttons": ["A", "B"], "hold_ms": 40, "wait_ms": 20}]}}}).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with urllib.request.urlopen(req_imp, timeout=3) as resp:
                    imp = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(imp["profile"]["remaps"]["1"], 162)
                self.assertEqual(imp["profile"]["macros"]["2"]["steps"][0]["buttons"], [160, 161])

                # 3. Telemetry poll works cleanly with token
                req_tel = urllib.request.Request(
                    f"{base}/api/telemetry?after=-1",
                    headers={"X-Studio-Token": token},
                    method="GET",
                )
                with urllib.request.urlopen(req_tel, timeout=3) as resp:
                    tel = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(tel["connected"])

                # 4. /api/bye accepts sendBeacon-style JSON Blob body token without X-Studio-Token header
                req_bye = urllib.request.Request(
                    f"{base}/api/bye",
                    data=json.dumps({"token": token}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_bye, timeout=3) as resp:
                    bye_res = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(bye_res["ok"])
                self.assertIsNotNone(srv.bye_at)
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

        with tempfile.TemporaryDirectory() as tmp:
            mgr = StudioStateManager(
                session=ControllerSession(
                    scan_fn=fake_scan,
                    transport_factory=FakeHotplugTransport,
                    backups_dir=pathlib.Path(tmp) / "backups",
                ),
                logs_dir=pathlib.Path(tmp) / "logs",
            )
            srv = StudioHTTPServer(state=mgr, auth_token="test-token")
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            hdrs = {"Content-Type": "application/json", "X-Studio-Token": "test-token"}

            def post_expect_status(path: str, payload: object, expected: int = 400) -> None:
                req = urllib.request.Request(
                    f"{base}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=3)
                self.assertEqual(ctx.exception.code, expected)
                ctx.exception.close()

            try:
                post_expect_status("/api/draft", [1, 2, 3])
                post_expect_status("/api/draft", {"profile": "not-a-dict"})
                post_expect_status("/api/apply_ram", {})
                post_expect_status("/api/save_flash", {"profile": None})
                post_expect_status("/api/test_rumble", {"left": None, "right": 50})
                post_expect_status("/api/test_rumble", {"left": True, "right": 50})
                post_expect_status("/api/preview_rgb", {"brightness": None})
                post_expect_status("/api/validate_import", ["bad"])
                # Backup path traversal & invalid name rejection
                post_expect_status("/api/restore_backup", {"name": "../secret.json"})
                post_expect_status("/api/restore_backup", {"name": "d10_20261128_120000.json\n"})
                post_expect_status("/api/restore_backup", {"name": "arbitrary.json"})
            finally:
                mgr.stop()
                srv.shutdown()
                srv.server_close()

    def test_http_security_guards_token_host_origin_and_content_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = StudioStateManager(
                session=ControllerSession(
                    scan_fn=lambda: DevicePresence(mode="disconnected"),
                    transport_factory=FakeHotplugTransport,
                    backups_dir=pathlib.Path(tmp) / "backups",
                ),
                logs_dir=pathlib.Path(tmp) / "logs",
            )
            token = "super-secret-token-123"
            srv = StudioHTTPServer(state=mgr, auth_token=token)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            port = srv.server_address[1]

            def raw_req(
                method: str,
                path: str,
                headers: dict[str, str],
                body: bytes = b"",
            ) -> int:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                try:
                    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
                    for k, v in headers.items():
                        conn.putheader(k, v)
                    if method == "POST":
                        conn.putheader("Content-Length", str(len(body)))
                    conn.endheaders()
                    if body:
                        conn.send(body)
                    resp = conn.getresponse()
                    resp.read()
                    return resp.status
                finally:
                    conn.close()

            valid_host = f"127.0.0.1:{port}"
            valid_origin = f"http://127.0.0.1:{port}"
            try:
                # 1. Missing token => 403
                self.assertEqual(raw_req("GET", "/api/state", {"Host": valid_host}), 403)
                self.assertEqual(raw_req("GET", "/api/diagnostics", {"Host": valid_host}), 403)
                self.assertEqual(
                    raw_req("POST", "/api/factory_reset", {"Host": valid_host, "Content-Type": "application/json"}, b"{}"),
                    403,
                )
                self.assertEqual(
                    raw_req("POST", "/api/bye", {"Host": valid_host, "Content-Type": "application/json"}, b"{}"),
                    403,
                )

                # 2. Wrong token => 403
                self.assertEqual(
                    raw_req(
                        "POST",
                        "/api/save_flash",
                        {"Host": valid_host, "X-Studio-Token": "wrong", "Content-Type": "application/json"},
                        b"{}",
                    ),
                    403,
                )
                self.assertEqual(
                    raw_req(
                        "POST",
                        "/api/bye",
                        {"Host": valid_host, "Content-Type": "application/json"},
                        b'{"token":"wrong"}',
                    ),
                    403,
                )

                # 3. False Host => 403 (both static and API routes)
                self.assertEqual(raw_req("GET", "/", {"Host": "evil.com:80"}), 403)
                self.assertEqual(raw_req("GET", "/assets/app.js", {"Host": f"localhost:{port}"}), 403)
                self.assertEqual(
                    raw_req("GET", "/api/state", {"Host": "evil.com", "X-Studio-Token": token}),
                    403,
                )

                # 4. Foreign Origin => 403
                self.assertEqual(
                    raw_req(
                        "POST",
                        "/api/draft",
                        {
                            "Host": valid_host,
                            "Origin": "https://evil.example",
                            "X-Studio-Token": token,
                            "Content-Type": "application/json",
                        },
                        b"{}",
                    ),
                    403,
                )

                # 5. Content-Type text/plain => 415
                self.assertEqual(
                    raw_req(
                        "POST",
                        "/api/draft",
                        {
                            "Host": valid_host,
                            "Origin": valid_origin,
                            "X-Studio-Token": token,
                            "Content-Type": "text/plain",
                        },
                        b"{}",
                    ),
                    415,
                )

                # 6. Normal flow with valid Host + Origin + Token + application/json => 200
                self.assertEqual(
                    raw_req(
                        "GET",
                        "/api/state",
                        {"Host": valid_host, "Origin": valid_origin, "X-Studio-Token": token},
                    ),
                    200,
                )
                self.assertEqual(
                    raw_req(
                        "GET",
                        "/api/diagnostics",
                        {"Host": valid_host, "Origin": valid_origin, "X-Studio-Token": token},
                    ),
                    200,
                )
                self.assertEqual(
                    raw_req(
                        "POST",
                        "/api/draft",
                        {
                            "Host": valid_host,
                            "Origin": valid_origin,
                            "X-Studio-Token": token,
                            "Content-Type": "application/json",
                        },
                        b'{"profile":{}}',
                    ),
                    200,
                )
            finally:
                mgr.stop()
                srv.shutdown()
                srv.server_close()

    def test_diagnostics_endpoint_scrubs_user_paths_and_tokens(self) -> None:
        import logging

        from d10_configurator.session import STUDIO_LOGGER_NAME

        token = "diag-secret-tok-999"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            mgr = StudioStateManager(
                session=ControllerSession(
                    scan_fn=lambda: DevicePresence(mode="dinput", mi02_path="fake", usb_instances=["USB\\VID_11C0&PID_5505"]),
                    transport_factory=FakeHotplugTransport,
                    backups_dir=tmp_path / "backups",
                ),
                logs_dir=tmp_path / "logs",
            )
            srv = StudioHTTPServer(state=mgr, auth_token=token)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                logger = logging.getLogger(STUDIO_LOGGER_NAME)
                logger.warning("Fallo leyendo C:\\Users\\DavidPrivado\\AppData\\Local\\secret con token=%s", token)
                logger.warning("Ruta posix /home/alice_privada/.config/d10.json")
                mgr.last_error = f"Error en {pathlib.Path.home()} y /Users/bob_privado token={token}"

                req = urllib.request.Request(
                    f"{base}/api/diagnostics",
                    headers={"X-Studio-Token": token},
                    method="GET",
                )
                with urllib.request.urlopen(req, timeout=3) as resp:
                    diag = json.loads(resp.read().decode("utf-8"))

                self.assertIn("app_version", diag)
                self.assertIn("python_version", diag)
                self.assertIn("mode", diag)
                self.assertIn("usb_instances", diag)
                self.assertIn("firmware_info", diag)
                self.assertIn("last_error", diag)
                self.assertLessEqual(len(diag["log_tail"]), 100)

                serialized = json.dumps(diag)
                for leak in ("DavidPrivado", "alice_privada", "bob_privado", token, str(pathlib.Path.home())):
                    self.assertNotIn(leak, serialized)
            finally:
                mgr.stop()
                srv.shutdown()
                srv.server_close()

    def test_hid_scan_endpoint_token_filter_and_all_flag(self) -> None:
        recorded_calls: list[tuple[object, bool]] = []

        def fake_hid_scan(vid_filter=None, include_all=False):
            recorded_calls.append((vid_filter, include_all))
            rows = [
                {
                    "vid": 0x11C0,
                    "vid_hex": "0x11C0",
                    "pid": 0x5505,
                    "pid_hex": "0x5505",
                    "mi": 2,
                    "mi_label": "MI_02",
                    "path": "hid#vid_11c0&pid_5505&mi_02",
                    "product_name": "EasySMX D10",
                    "usage_page": 0xFFA0,
                    "usage_page_hex": "0xFFA0",
                    "usage": 1,
                    "usage_hex": "0x0001",
                    "input_report_len": 64,
                    "output_report_len": 64,
                    "feature_report_len": 0,
                    "suspect": True,
                }
            ]
            if include_all:
                rows.append(
                    {
                        "vid": 0x046D,
                        "vid_hex": "0x046D",
                        "pid": 0xC52B,
                        "pid_hex": "0xC52B",
                        "mi": 0,
                        "mi_label": "MI_00",
                        "path": "hid#vid_046d&pid_c52b&mi_00",
                        "product_name": "Mouse",
                        "usage_page": 1,
                        "usage_page_hex": "0x0001",
                        "usage": 2,
                        "usage_hex": "0x0002",
                        "input_report_len": 8,
                        "output_report_len": 0,
                        "feature_report_len": 0,
                        "suspect": False,
                    }
                )
            return rows

        token = "hid-scan-tok-123"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            mgr = StudioStateManager(
                session=ControllerSession(
                    scan_fn=lambda: DevicePresence(mode="disconnected"),
                    transport_factory=FakeHotplugTransport,
                    backups_dir=tmp_path / "backups",
                ),
                logs_dir=tmp_path / "logs",
                hid_scan_fn=fake_hid_scan,
            )
            srv = StudioHTTPServer(state=mgr, auth_token=token)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                # Without token => 403
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(f"{base}/api/hid_scan", timeout=3)
                self.assertEqual(ctx.exception.code, 403)
                ctx.exception.close()

                # Default scan
                req1 = urllib.request.Request(f"{base}/api/hid_scan", headers={"X-Studio-Token": token})
                with urllib.request.urlopen(req1, timeout=3) as resp:
                    d1 = json.loads(resp.read().decode("utf-8"))
                self.assertFalse(d1["include_all"])
                self.assertEqual(d1["count"], 1)

                # all=1 + extra vid filter
                req2 = urllib.request.Request(
                    f"{base}/api/hid_scan?all=1&vid=0x2DC8", headers={"X-Studio-Token": token}
                )
                with urllib.request.urlopen(req2, timeout=3) as resp:
                    d2 = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(d2["include_all"])
                self.assertEqual(d2["extra_vid"], "0x2DC8")
                self.assertEqual(d2["count"], 2)
                self.assertEqual(recorded_calls, [(None, False), (0x2DC8, True)])

                # Invalid vid => 400
                req_bad = urllib.request.Request(
                    f"{base}/api/hid_scan?vid=not_hex", headers={"X-Studio-Token": token}
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_bad:
                    urllib.request.urlopen(req_bad, timeout=3)
                self.assertEqual(ctx_bad.exception.code, 400)
                ctx_bad.exception.close()
            finally:
                mgr.stop()
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
