"""Unit tests for ControllerSession hot-plug, X-Input switch, and transparent reconnect."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.hid_win32 import DeviceDisconnectedError, DevicePresence  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    CMD_HW_INFO,
    CMD_READ_ALL_CFG,
    CMD_READ_MACROS,
    CMD_READ_REMAPS,
    CMD_READ_RGB,
    CMD_SAVE_FLASH,
    CMD_STATUS,
    ControllerProfile,
    REPORT_ID_IN,
    REPORT_SIZE,
    assert_packet_safe,
)
from d10_configurator.session import ControllerSession  # noqa: E402


class FakeHotplugTransport:
    """Simulated MI_02 transport that can lose USB connection (mode switch) mid-session."""

    def __init__(self, path: str, fail_writes: bool = False) -> None:
        self.path = path
        self.fail_writes = fail_writes
        self.closed = False
        self._broken = False
        self.tx_packets: list[bytes] = []
        self.rx_queue: list[bytes] = []

    @property
    def is_alive(self) -> bool:
        return not self.closed and not self._broken

    def _queue_multi(self, cmd: int, sub: int, has_sub: bool, payload: bytes, seq: int) -> None:
        chunk_size = 40
        chunks = [payload[i : i + chunk_size] for i in range(0, len(payload), chunk_size)] or [b""]
        tot = len(chunks)
        for idx, ch in enumerate(chunks, 1):
            if has_sub:
                frame = bytes([len(ch) + 6, cmd, sub, tot, idx]) + ch + bytes([seq])
            else:
                frame = bytes([len(ch) + 5, cmd, tot, idx]) + ch + bytes([seq])
            self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))

    def write_report(self, packet64: bytes) -> None:
        if self.closed or self._broken:
            raise DeviceDisconnectedError("Dispositivo desconectado (WinError 1167)")
        assert_packet_safe(packet64)
        if self.fail_writes:
            self._broken = True
            raise DeviceDisconnectedError("Mando cambiado a X-Input (WinError 1167)")
        self.tx_packets.append(packet64)
        frame_len = packet64[1]
        cmd = packet64[2]
        sub = packet64[3] if frame_len >= 4 else 0
        seq = packet64[frame_len]
        if cmd == CMD_STATUS:
            frame = bytes([8, cmd, 0x01, 0x01, 0x01, 0x64, 0x00, seq])
            self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))
        elif cmd == CMD_HW_INFO:
            frame = bytes([6, cmd, 0x01, 0x02, 0x03, seq])
            self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))
        elif cmd == CMD_READ_RGB:
            self._queue_multi(cmd, sub, False, bytes.fromhex("01 01 01 01 01 01 01 06 01 64 32 02 00 00"), seq)
        elif cmd == CMD_READ_ALL_CFG:
            raw_cfg = bytes.fromhex(
                "18 a1 02 0c a0 02 0c a3 02 0c a2 02 0c a4 02 0c a7 02 0c a5 02 0c a8 02 0c "
                "12 08 5f 00 00 02 1e 1e 46 46 08 5f 00 00 02 1e 1e 46 46 "
                "25 00 0a 64 64 00 0a 64 64 00 0a 64 64 00 0a 64 64 00 "
                "00 64 00 a8 00 02 1e 1e 46 46 00 64 00 a8 00 02 1e 1e 46 46 "
                "02 64 64 09 00 00 00 00 00 00 a5 00 00"
            )
            self._queue_multi(cmd, sub, True, raw_cfg, seq)
        elif cmd == CMD_READ_REMAPS:
            raw_r = bytes.fromhex("06 00 a0 a0 00 a1 a1")
            self._queue_multi(cmd, sub, False, raw_r, seq)
        elif cmd == CMD_READ_MACROS:
            raw_m = bytes.fromhex("01 01 00 00 00 00 01 00 00 00 00 00 00 02 01 00 00 00 00 01 00 00 00 00 00 00")
            self._queue_multi(cmd, sub, True, raw_m, seq)
        else:
            frame = bytes([4, cmd, 0x00, seq])
            self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))

    def read_report(self, timeout_ms: int = 40):
        if self.closed or self._broken:
            raise DeviceDisconnectedError("Dispositivo desconectado (WinError 1167)")
        if self.rx_queue:
            return self.rx_queue.pop(0)
        return None

    def drain(self) -> int:
        self.rx_queue.clear()
        return 0

    def close(self) -> None:
        self.closed = True


class SessionHotplugTests(unittest.TestCase):
    def test_xinput_switch_and_back_recovers_without_losing_edits(self) -> None:
        state = {"mode": "dinput", "gen": 1, "transports": []}

        def fake_scan() -> DevicePresence:
            if state["mode"] == "dinput":
                return DevicePresence(mode="dinput", mi02_path=f"mi02_gen{state['gen']}", usb_instances=["D10"])
            return DevicePresence(mode="xinput", mi02_path=None, usb_instances=["X360"])

        def make_tr(path: str) -> FakeHotplugTransport:
            tr = FakeHotplugTransport(path)
            state["transports"].append(tr)
            return tr

        events = []
        sess = ControllerSession(
            scan_fn=fake_scan,
            transport_factory=make_tr,
            on_connection_event=events.append,
        )
        try:
            pres, prof, err = sess.scan_and_connect(read_profile=True)
            self.assertIsNone(err)
            self.assertEqual(pres.mode, "dinput")
            self.assertIsNotNone(prof)
            self.assertTrue(sess.connected)

            # Simulate user switching to X-Input -> first handle dies while UI is open
            old_tr = state["transports"][-1]
            state["mode"] = "xinput"
            old_tr._broken = True

            # poll_usb_watcher waits while still in xinput
            ev_x = sess.poll_usb_watcher(has_unsaved_edits=True)
            self.assertIsNotNone(ev_x)
            self.assertEqual(ev_x[1].mode, "xinput")
            self.assertFalse(sess.connected)

            # User switches BACK to D-Input without pressing Reconnect!
            state["mode"] = "dinput"
            state["gen"] = 2
            ev_back = sess.poll_usb_watcher(has_unsaved_edits=True)
            self.assertIsNotNone(ev_back)
            assert ev_back is not None
            # Must keep unsaved UI edits (no profile overwrite)
            self.assertEqual(ev_back[0], "reconnected_keep_edits")
            self.assertIsNone(ev_back[2])
            self.assertTrue(sess.connected)

            # Now user edits a parameter and saves to Flash -> succeeds on gen2 transport
            custom_prof = ControllerProfile()
            sess.run_cmd(lambda c: (c.apply_full_profile_ram(custom_prof), c.save_to_flash()))
            gen2_tr = state["transports"][-1]
            self.assertEqual(gen2_tr.path, "mi02_gen2")
            self.assertEqual(gen2_tr.tx_packets[-1][2], CMD_SAVE_FLASH)
        finally:
            sess.disconnect()

    def test_run_cmd_auto_recovers_if_stale_handle_detected_at_write_time(self) -> None:
        state = {"gen": 1, "fail_gen1_write": True, "transports": []}

        def fake_scan() -> DevicePresence:
            return DevicePresence(mode="dinput", mi02_path=f"mi02_gen{state['gen']}", usb_instances=["D10"])

        def make_tr(path: str) -> FakeHotplugTransport:
            # First transport breaks as soon as write_report is attempted after switch
            fail_on_write = (path == "mi02_gen1" and state["fail_gen1_write"])
            tr = FakeHotplugTransport(path, fail_writes=False)
            state["transports"].append(tr)
            return tr

        sess = ControllerSession(scan_fn=fake_scan, transport_factory=make_tr)
        try:
            _, _, err = sess.scan_and_connect(read_profile=True)
            self.assertIsNone(err)
            # Mark gen1 broken on write (simulates user clicking Save before watcher fired)
            state["gen"] = 2
            state["transports"][0].fail_writes = True

            sess.run_cmd(lambda c: c.save_to_flash())
            self.assertEqual(state["transports"][-1].path, "mi02_gen2")
            self.assertEqual(state["transports"][-1].tx_packets[-1][2], CMD_SAVE_FLASH)
        finally:
            sess.disconnect()


if __name__ == "__main__":
    unittest.main()
