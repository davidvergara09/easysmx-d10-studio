"""Unit tests for ControllerSession hot-plug, X-Input switch, and transparent reconnect."""

from __future__ import annotations

from datetime import datetime, timedelta
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.demo import DemoTransport  # noqa: E402
from d10_configurator.hid_win32 import DeviceDisconnectedError, DevicePresence  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    CMD_SAVE_FLASH,
    CMD_SET_REMAP,
    ControllerProfile,
    REPORT_ID_IN,
    REPORT_SIZE,
)
from d10_configurator.session import (  # noqa: E402
    ControllerSession,
    ProfileBackupManager,
    default_backups_dir,
)


class FakeHotplugTransport(DemoTransport):
    """Simulated MI_02 transport inheriting stateful DemoTransport without auto-telemetry."""

    def __init__(self, path: str, fail_writes: bool = False, **kwargs) -> None:
        kwargs.setdefault("emit_telemetry", False)
        super().__init__(path=path, fail_writes=fail_writes, **kwargs)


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
        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=fake_scan,
                transport_factory=make_tr,
                on_connection_event=events.append,
                backups_dir=pathlib.Path(tmp),
            )
            try:
                pres, prof, err = sess.scan_and_connect(read_profile=True)
                self.assertIsNone(err)
                self.assertEqual(pres.mode, "dinput")
                self.assertIsNotNone(prof)
                self.assertTrue(sess.connected)
                self.assertEqual(len(sess.backup_manager.list_backups()), 1)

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
                # Also creates pre-flash backup because reconnect kept read_profile=False
                custom_prof = ControllerProfile()
                sess.apply_profile(custom_prof, save_flash=True)
                gen2_tr = state["transports"][-1]
                self.assertEqual(gen2_tr.path, "mi02_gen2")
                self.assertEqual(gen2_tr.tx_packets[-1][2], CMD_SAVE_FLASH)
                self.assertEqual(len(sess.backup_manager.list_backups()), 2)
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

        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=fake_scan,
                transport_factory=make_tr,
                backups_dir=pathlib.Path(tmp),
            )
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

    def test_backup_rotation_path_validation_and_appdata_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bdir = pathlib.Path(tmp) / "backups"
            mgr = ProfileBackupManager(backups_dir=bdir, max_backups=20)
            base_dt = datetime(2026, 11, 28, 12, 0, 0)
            prof = ControllerProfile()
            prof.stick_swap_mode = 1
            for i in range(25):
                mgr.save_backup(prof, now=base_dt + timedelta(seconds=i))

            listed = mgr.list_backups()
            self.assertEqual(len(listed), 20)
            # Oldest 5 (00..04) evicted; newest (24) first
            self.assertEqual(listed[0]["name"], "d10_20261128_120024.json")
            self.assertEqual(listed[-1]["name"], "d10_20261128_120005.json")
            loaded = mgr.load_backup(listed[0]["name"])
            self.assertEqual(loaded.stick_swap_mode, 1)

            # Path traversal and invalid names must be rejected
            for bad in ("../d10_20261128_120024.json", "foo.json", "d10_20261128_120024.json\n", ""):
                with self.assertRaises(ValueError):
                    mgr.load_backup(bad)

            # APPDATA vs ~/.easysmx_d10_studio/backups fallback
            old_appdata = os.environ.get("APPDATA")
            try:
                os.environ["APPDATA"] = tmp
                self.assertEqual(default_backups_dir(), pathlib.Path(tmp) / "EasySMX D10 Studio" / "backups")
                os.environ.pop("APPDATA", None)
                self.assertEqual(default_backups_dir(), pathlib.Path.home() / ".easysmx_d10_studio" / "backups")
            finally:
                if old_appdata is not None:
                    os.environ["APPDATA"] = old_appdata
                else:
                    os.environ.pop("APPDATA", None)

    def test_apply_and_save_flash_rollback_after_fifth_packet_failure(self) -> None:
        class CountingFailTransport(FakeHotplugTransport):
            def __init__(self, path: str, fail_on_writes: set[int]) -> None:
                super().__init__(path)
                self.post_connect_writes = 0
                self.tracking = False
                self.fail_on_writes = set(fail_on_writes)

            def write_report(self, packet64: bytes) -> None:
                if self.tracking:
                    self.post_connect_writes += 1
                    if self.post_connect_writes in self.fail_on_writes:
                        assert_packet_safe(packet64)
                        raise TimeoutError("Timeout simulado en paquete 5")
                super().write_report(packet64)

        transports: list[CountingFailTransport] = []
        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=lambda: DevicePresence(mode="dinput", mi02_path="fake_mi02"),
                transport_factory=lambda p: (transports.append(CountingFailTransport(p, {5})), transports[-1])[1],
                backups_dir=pathlib.Path(tmp),
            )
            try:
                _, baseline_prof, err = sess.scan_and_connect(read_profile=True)
                self.assertIsNone(err)
                assert baseline_prof is not None
                tr = transports[-1]
                connect_pkts = len(tr.tx_packets)
                tr.tracking = True

                edited = ControllerProfile()
                edited.remaps[0x01] = 0xA3  # change M1 -> Y
                edited.left_stick.inner_deadzone = 33

                with self.assertRaises(RuntimeError) as ctx:
                    sess.apply_profile(edited, save_flash=True)

                msg = str(ctx.exception)
                self.assertIn("reasignaciones y macros", msg)
                self.assertIn("Rollback en RAM exitoso", msg)

                sent_after = tr.tx_packets[connect_pkts:]
                # Must NEVER send CMD_SAVE_FLASH after mid-apply failure
                self.assertNotIn(CMD_SAVE_FLASH, [p[2] for p in sent_after])
                remap_pkts = [p for p in sent_after if p[2] == CMD_SET_REMAP]
                self.assertGreater(len(remap_pkts), 4)
                # Final M1 remap packet comes from rollback baseline, not edited.remaps[0x01]==0xA3
                m1_pkts = [p for p in remap_pkts if p[3] == 0x01]
                self.assertGreaterEqual(len(m1_pkts), 1)
                self.assertEqual(m1_pkts[-1][4], baseline_prof.remaps.get(0x01, 0x01))

                # Also verify clear Spanish message when rollback itself fails
                tr.fail_on_writes = {tr.post_connect_writes + 5, tr.post_connect_writes + 6}
                with self.assertRaises(RuntimeError) as ctx_rb_fail:
                    sess.apply_profile(edited, save_flash=False)
                self.assertIn("rollback automático en ram falló", str(ctx_rb_fail.exception).lower())
            finally:
                sess.disconnect()

    def test_hid_win32_non_windows_import_and_guards(self) -> None:
        import ctypes
        import importlib
        import unittest.mock as mock

        import d10_configurator.hid_win32 as hw

        # Reload with windll removed and sys.platform != "win32" to prove import succeeds off Windows
        with mock.patch.object(sys, "platform", "linux"):
            had_windll = hasattr(ctypes, "windll")
            saved_windll = getattr(ctypes, "windll", None)
            if had_windll:
                delattr(ctypes, "windll")
            try:
                importlib.reload(hw)
                self.assertEqual(hw.scan_connection_state().mode, "disconnected")
                self.assertIsNone(hw.find_mi02_path())
                self.assertEqual(hw.scan_usb_controller_instances(), [])
                with self.assertRaises(OSError) as ctx:
                    hw.Win32HidTransport("fake")
                self.assertIn("Solo Windows", str(ctx.exception))
            finally:
                if had_windll:
                    setattr(ctypes, "windll", saved_windll)
                importlib.reload(hw)

    def test_rotating_logger_rotates_and_respects_backup_count(self) -> None:
        import logging
        from d10_configurator.session import (
            STUDIO_LOGGER_NAME,
            close_studio_logging,
            configure_studio_logging,
            default_logs_dir,
        )

        with tempfile.TemporaryDirectory() as tmp:
            logs_dir = pathlib.Path(tmp) / "logs"
            try:
                log_file = configure_studio_logging(logs_dir=logs_dir, max_bytes=300, backup_count=3)
                logger = logging.getLogger(STUDIO_LOGGER_NAME)
                for idx in range(40):
                    logger.info("HID TX cmd=0x31 len=4 seq=%d msg=padding_to_trigger_rotation_%04d", idx % 250, idx)
                rotated = sorted(p.name for p in logs_dir.iterdir() if p.is_file())
                self.assertIn("studio.log", rotated)
                self.assertIn("studio.log.1", rotated)
                self.assertIn("studio.log.3", rotated)
                self.assertNotIn("studio.log.4", rotated)
                self.assertLessEqual(len(rotated), 4)
            finally:
                close_studio_logging()

            # APPDATA vs home fallback for default_logs_dir
            old_appdata = os.environ.get("APPDATA")
            try:
                os.environ["APPDATA"] = tmp
                self.assertEqual(default_logs_dir(), pathlib.Path(tmp) / "EasySMX D10 Studio" / "logs")
                os.environ.pop("APPDATA", None)
                self.assertEqual(default_logs_dir(), pathlib.Path.home() / ".easysmx_d10_studio" / "logs")
            finally:
                if old_appdata is not None:
                    os.environ["APPDATA"] = old_appdata
                else:
                    os.environ.pop("APPDATA", None)

    def test_enumerate_hid_interfaces_parsing_ordering_and_readonly_safety(self) -> None:
        import ast
        import ctypes
        import unittest.mock as mock

        import d10_configurator.hid_win32 as hw

        # 1. Path parsing across wired, dongle, and BT HID path formats
        vid, pid, mi = hw.parse_hid_path_ids(
            r"\\?\hid#vid_11c0&pid_5505&mi_02#7&1234abcd&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
        )
        self.assertEqual((vid, pid, mi), (0x11C0, 0x5505, 2))
        self.assertEqual(
            hw.shorten_hid_path(
                r"\\?\hid#vid_11c0&pid_5505&mi_02#7&1234abcd&0&0000#{4d1e55b2-f16f-11cf-88cb-001111000030}"
            ),
            r"hid#vid_11c0&pid_5505&mi_02#7&1234abcd&0&0000",
        )
        self.assertEqual(
            hw.parse_hid_path_ids(r"\\?\hid#{00001124-0000-1000-8000-00805f9b34fb}_vid&0002045e_pid&028e"),
            (0x045E, 0x028E, None),
        )
        self.assertEqual(hw.parse_hid_path_ids(r"\\?\hid#virtual_device"), (None, None, None))

        # 2. Suspect detection & stable ordering
        e_other = {
            "vid": 0x046D,
            "pid": 0xC52B,
            "mi": 1,
            "usage_page": 0x01,
            "usage": 0x06,
            "path": "hid#vid_046d&pid_c52b&mi_01",
            "product_name": "Logitech Receiver",
            "suspect": hw.is_suspect_hid_interface(0x046D, 0xC52B, "hid#vid_046d&pid_c52b&mi_01", "Logitech Receiver"),
        }
        e_named_d10 = {
            "vid": 0x2DC8,
            "pid": 0x1001,
            "mi": 0,
            "usage_page": 0xFFA0,
            "usage": 0x01,
            "path": "hid#vid_2dc8&pid_1001&mi_00",
            "product_name": "EasySMX D10 Dongle",
            "suspect": hw.is_suspect_hid_interface(0x2DC8, 0x1001, "hid#vid_2dc8&pid_1001&mi_00", "EasySMX D10 Dongle"),
        }
        e_11c0 = {
            "vid": 0x11C0,
            "pid": 0x5505,
            "mi": 2,
            "usage_page": 0xFFA0,
            "usage": 0x01,
            "path": "hid#vid_11c0&pid_5505&mi_02",
            "product_name": "Controller",
            "suspect": hw.is_suspect_hid_interface(0x11C0, 0x5505, "hid#vid_11c0&pid_5505&mi_02", "Controller"),
        }
        self.assertFalse(e_other["suspect"])
        self.assertTrue(e_named_d10["suspect"])
        self.assertTrue(e_11c0["suspect"])

        s1 = hw.normalize_and_sort_hid_entries([e_other, e_named_d10, e_11c0])
        s2 = hw.normalize_and_sort_hid_entries(list(reversed(s1)))
        self.assertEqual([r["path"] for r in s1], [r["path"] for r in s2])
        self.assertEqual([r["path"] for r in s1], [e_11c0["path"], e_named_d10["path"], e_other["path"]])

        # 3. Static AST safety proof: read-only enumeration helpers NEVER reference WriteFile, GENERIC_WRITE, or GENERIC_READ
        src = pathlib.Path(hw.__file__).read_text(encoding="utf-8")
        tree = ast.parse(src)
        readonly_funcs = {
            "parse_hid_path_ids",
            "shorten_hid_path",
            "is_suspect_hid_interface",
            "normalize_and_sort_hid_entries",
            "_normalize_vid_filter",
            "_read_interface_path",
            "_query_hid_readonly_caps",
            "enumerate_hid_interfaces",
        }
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in readonly_funcs:
                names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
                attrs = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
                self.assertNotIn("WriteFile", names | attrs)
                self.assertNotIn("GENERIC_WRITE", names)
                self.assertNotIn("GENERIC_READ", names)

        # 4. Runtime mock proving CreateFileW is called strictly with dwDesiredAccess=0 and WriteFile is untouched
        sample_paths = [
            r"\\?\hid#vid_046d&pid_c52b&mi_00#7&aaa#{4d1e55b2-f16f-11cf-88cb-001111000030}",
            r"\\?\hid#vid_11c0&pid_5505&mi_02#7&bbb#{4d1e55b2-f16f-11cf-88cb-001111000030}",
        ]
        desired_access_calls: list[int] = []
        write_file_calls = 0

        class FakeSetupApi:
            def SetupDiGetClassDevsW(self, *_a):
                return 100

            def SetupDiEnumDeviceInterfaces(self, _d, _i, _g, idx, _out):
                return idx < len(sample_paths)

            def SetupDiGetDeviceInterfaceDetailW(self, _d, _ifd, buf, sz, req_ptr, _di):
                # Distinguish index using call order on req_ptr vs buf!
                if buf is None:
                    FakeSetupApi._cur = getattr(FakeSetupApi, "_next", 0)
                    FakeSetupApi._next = (FakeSetupApi._cur + 1) % len(sample_paths)
                    raw = sample_paths[FakeSetupApi._cur]
                    ctypes.cast(req_ptr, ctypes.POINTER(ctypes.c_uint32))[0] = 4 + (len(raw) + 1) * 2
                    return True
                return True

            def SetupDiDestroyDeviceInfoList(self, _d):
                return True

        class FakeHid:
            def HidD_GetHidGuid(self, _g):
                return None

            def HidD_GetProductString(self, _h, buf, _sz):
                val = "EasySMX D10" if FakeKernel._last_idx == 1 else "Mouse"
                buf.value = val
                return True

            def HidD_GetPreparsedData(self, _h, ppd_ptr):
                ctypes.cast(ppd_ptr, ctypes.POINTER(ctypes.c_void_p))[0] = 1
                return True

            def HidP_GetCaps(self, _ppd, caps_ptr):
                caps = ctypes.cast(caps_ptr, ctypes.POINTER(hw._HIDP_CAPS)).contents
                caps.UsagePage = 0xFFA0 if FakeKernel._last_idx == 1 else 0x0001
                caps.Usage = 0x0001
                caps.InputReportByteLength = 64
                caps.OutputReportByteLength = 64
                caps.FeatureReportByteLength = 0
                return 0x00110000

            def HidD_FreePreparsedData(self, _ppd):
                return True

        class FakeKernel:
            _last_idx = 0

            def CreateFileW(self, path, desired_access, *_rest):
                desired_access_calls.append(int(desired_access))
                FakeKernel._last_idx = 1 if "11c0" in path else 0
                return 200

            def WriteFile(self, *_a):
                nonlocal write_file_calls
                write_file_calls += 1
                return False

            def CloseHandle(self, _h):
                return True

        FakeSetupApi._next = 0
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(
            hw, "_load_win32", return_value=(FakeSetupApi(), FakeHid(), FakeKernel())
        ), mock.patch.object(
            hw, "_read_interface_path", side_effect=lambda _b: sample_paths[FakeSetupApi._cur]
        ):
            filtered = hw.enumerate_hid_interfaces()
            self.assertEqual(len(filtered), 1)
            self.assertEqual(filtered[0]["vid"], 0x11C0)
            self.assertEqual(filtered[0]["mi"], 2)
            self.assertEqual(filtered[0]["product_name"], "EasySMX D10")
            self.assertEqual(filtered[0]["output_report_len"], 64)
            self.assertTrue(filtered[0]["suspect"])

            FakeSetupApi._next = 0
            all_rows = hw.enumerate_hid_interfaces(include_all=True)
            self.assertEqual(len(all_rows), 2)
            self.assertEqual([r["vid"] for r in all_rows], [0x11C0, 0x046D])
            self.assertEqual(all_rows[1]["suspect"], False)

        self.assertTrue(desired_access_calls)
        self.assertTrue(all(acc == 0 for acc in desired_access_calls))
        self.assertEqual(write_file_calls, 0)


if __name__ == "__main__":
    unittest.main()
