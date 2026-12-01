"""Tests for the desktop launcher lifecycle, Edge profile handling and the SSE stream."""

from __future__ import annotations

import http.client
import json
import os
import pathlib
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.desktop import (  # noqa: E402
    LEGACY_TEMP_PROFILE_PREFIX,
    SingleInstanceLock,
    _prepare_edge_profile,
    _should_stop_waiting,
    cleanup_legacy_temp_profiles,
    create_demo_state,
)
from d10_configurator.server import StudioHTTPServer  # noqa: E402


class LifecycleTests(unittest.TestCase):
    def test_minimized_window_with_stale_heartbeat_keeps_running(self) -> None:
        # Edge alive, page silent for 10 minutes (throttled while minimized): never exit.
        self.assertFalse(
            _should_stop_waiting(
                proc_running=True, has_proc=True, bye_at=None,
                client_seen=True, last_heartbeat=0.0, now=600.0,
            )
        )

    def test_exit_after_goodbye_without_reload(self) -> None:
        self.assertTrue(
            _should_stop_waiting(
                proc_running=True, has_proc=True, bye_at=10.0,
                client_seen=True, last_heartbeat=10.0, now=11.5,
            )
        )
        # Reload: goodbye just sent, page not back yet -> keep waiting briefly.
        self.assertFalse(
            _should_stop_waiting(
                proc_running=True, has_proc=True, bye_at=10.0,
                client_seen=True, last_heartbeat=10.0, now=10.5,
            )
        )

    def test_exit_when_window_process_gone(self) -> None:
        self.assertTrue(
            _should_stop_waiting(
                proc_running=False, has_proc=True, bye_at=None,
                client_seen=True, last_heartbeat=0.0, now=3.0,
            )
        )
        # Handed off to another Edge process that is still streaming: keep serving.
        self.assertFalse(
            _should_stop_waiting(
                proc_running=False, has_proc=True, bye_at=None,
                client_seen=True, last_heartbeat=9.5, now=10.0,
            )
        )


class EdgeProfileTests(unittest.TestCase):
    def test_existing_preferences_are_merged_not_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = pathlib.Path(tmp)
            (pdir / "Default").mkdir(parents=True)
            placement = {"app_window_placement": {"x": 1}}
            (pdir / "Default" / "Preferences").write_text(
                json.dumps({"browser": placement, "signin": {"allowed": True}}), encoding="utf-8"
            )
            _prepare_edge_profile(pdir)
            prefs = json.loads((pdir / "Default" / "Preferences").read_text(encoding="utf-8"))
            self.assertEqual(prefs["browser"]["app_window_placement"], {"x": 1})
            self.assertTrue(prefs["browser"]["has_seen_welcome_page"])
            self.assertFalse(prefs["signin"]["allowed"])

    def test_corrupt_preferences_are_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdir = pathlib.Path(tmp)
            (pdir / "Default").mkdir(parents=True)
            (pdir / "Default" / "Preferences").write_text("{not json", encoding="utf-8")
            _prepare_edge_profile(pdir)
            prefs = json.loads((pdir / "Default" / "Preferences").read_text(encoding="utf-8"))
            self.assertFalse(prefs["signin"]["allowed"])

    def test_cleanup_only_removes_legacy_prefixed_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            legacy = root / f"{LEGACY_TEMP_PROFILE_PREFIX}abc123"
            (legacy / "Default").mkdir(parents=True)
            (legacy / "Default" / "Preferences").write_text("{}", encoding="utf-8")
            keep_dir = root / "easysmx_d10_demo_xyz"
            keep_dir.mkdir()
            keep_file = root / f"{LEGACY_TEMP_PROFILE_PREFIX}file.txt"
            keep_file.write_text("x", encoding="utf-8")

            self.assertEqual(cleanup_legacy_temp_profiles(root), 1)
            self.assertFalse(legacy.exists())
            self.assertTrue(keep_dir.exists())
            self.assertTrue(keep_file.exists())


@unittest.skipUnless(os.name == "nt", "Named mutex is Windows-only")
class SingleInstanceTests(unittest.TestCase):
    def test_second_lock_is_refused_until_first_released(self) -> None:
        name = f"Local\\EasySMX_D10_Studio_Test_{os.getpid()}"
        first = SingleInstanceLock(name)
        second = SingleInstanceLock(name)
        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
            first.release()
            self.assertTrue(second.acquire())
        finally:
            first.release()
            second.release()


class TelemetryStreamTests(unittest.TestCase):
    def _open_stream(self, port: int, path: str, headers: dict) -> http.client.HTTPResponse:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{port}", **headers})
        return conn.getresponse()

    def test_stream_requires_token_and_pushes_demo_telemetry(self) -> None:
        state, cleanup = create_demo_state()
        state.start()
        srv = StudioHTTPServer(state=state, auth_token="stream-token")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            denied = self._open_stream(port, "/api/stream?token=wrong", {})
            self.assertEqual(denied.status, 403)
            denied.read()

            resp = self._open_stream(port, "/api/stream?token=stream-token", {})
            self.assertEqual(resp.status, 200)
            self.assertTrue(resp.getheader("Content-Type", "").startswith("text/event-stream"))
            packet = None
            for _ in range(200):
                line = resp.fp.readline().decode("utf-8").strip()
                if line.startswith("data: "):
                    candidate = json.loads(line[len("data: "):])
                    if "sample" in candidate:
                        packet = candidate
                        break
            self.assertIsNotNone(packet, "No telemetry sample pushed over SSE")
            assert packet is not None
            self.assertIn("lx", packet["sample"])
            self.assertTrue(state.client_seen)
            resp.close()
        finally:
            cleanup()
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
