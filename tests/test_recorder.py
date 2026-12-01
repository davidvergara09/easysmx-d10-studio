"""Unit tests for Phase A button calibration and Phase B live macro recording."""

from __future__ import annotations

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.demo import DemoTransport, demo_scan  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    CMD_SAVE_FLASH,
    CMD_SET_MACRO,
    TelemetrySample,
)
from d10_configurator.recorder import (  # noqa: E402
    ButtonBinding,
    ButtonPressInterval,
    CalibrationProfile,
    CalibrationStore,
    analyze_recording_quality,
    detect_button_binding,
    events_to_steps,
    extract_button_edges,
)
from d10_configurator.server import StudioStateManager  # noqa: E402
from d10_configurator.session import ControllerSession  # noqa: E402


class RecorderTests(unittest.TestCase):
    def test_events_to_steps_chords_rounding_clamping_exclusion_and_truncation(self) -> None:
        # Chord A+B overlapping + rapid <10ms tap + >65s wait + excluded M1 + >16 steps
        events = [
            ButtonPressInterval(button_code=0x01, start_ts=0.0, end_ts=0.2),  # M1 excluded
            ButtonPressInterval(button_code=0xA0, start_ts=0.00, end_ts=0.10),
            ButtonPressInterval(button_code=0xA1, start_ts=0.02, end_ts=0.12),
            ButtonPressInterval(button_code=0xA2, start_ts=0.22, end_ts=0.223),  # 3ms -> 10ms
            ButtonPressInterval(button_code=0xA3, start_ts=80.223, end_ts=80.263),  # wait 80s -> 65000ms
        ]
        res = events_to_steps(events)
        self.assertFalse(res.truncated)
        self.assertEqual(len(res.steps), 3)
        self.assertEqual(res.steps[0].buttons, [0xA0, 0xA1])
        self.assertEqual(res.steps[0].hold_ms, 120)
        self.assertEqual(res.steps[0].wait_ms, 100)
        self.assertEqual(res.steps[1].buttons, [0xA2])
        self.assertEqual(res.steps[1].hold_ms, 10)
        self.assertEqual(res.steps[1].wait_ms, 65000)
        self.assertEqual(res.steps[2].buttons, [0xA3])
        self.assertEqual(res.steps[2].hold_ms, 40)

        # > 16 steps truncates to 16 with warning
        many = [
            ButtonPressInterval(button_code=0xA0, start_ts=i * 0.2, end_ts=i * 0.2 + 0.05)
            for i in range(20)
        ]
        res_many = events_to_steps(many)
        self.assertTrue(res_many.truncated)
        self.assertEqual(len(res_many.steps), 16)
        self.assertTrue(bool(res_many.warning))

    def test_extract_button_edges_on_synthetic_telemetry(self) -> None:
        cal = CalibrationProfile(
            vid=0x11C0,
            pid=0x5505,
            fw_label="HW/FW 01.02.03",
            bindings={
                0xA0: ButtonBinding(kind="bit", byte_idx=0, mask=0x10, pressed_val=0x10, idle_val=0x00),
                0xA1: ButtonBinding(kind="bit", byte_idx=0, mask=0x20, pressed_val=0x20, idle_val=0x00),
                0xA5: ButtonBinding(kind="analog", byte_idx=-1, axis="lt", threshold=128),
                0xD3: ButtonBinding(kind="hat_nibble", byte_idx=2, mask=0x0F, pressed_val=0x00, idle_val=0x08),
            },
        )
        frames = [
            (0.00, TelemetrySample(buttons_byte4=0x00, buttons_byte6=0x08, lt=0)),
            (0.01, TelemetrySample(buttons_byte4=0x10, buttons_byte6=0x08, lt=0)),   # A down
            (0.03, TelemetrySample(buttons_byte4=0x30, buttons_byte6=0x08, lt=0)),   # B down (chord)
            (0.07, TelemetrySample(buttons_byte4=0x00, buttons_byte6=0x08, lt=0)),   # both up
            (0.15, TelemetrySample(buttons_byte4=0x00, buttons_byte6=0x00, lt=200)), # DPAD_UP + LT
            (0.20, TelemetrySample(buttons_byte4=0x00, buttons_byte6=0x08, lt=10)),  # both up
        ]
        intervals = extract_button_edges(frames, cal)
        res = events_to_steps(intervals)
        self.assertEqual(len(res.steps), 2)
        self.assertEqual(res.steps[0].buttons, [0xA0, 0xA1])
        self.assertEqual(res.steps[0].hold_ms, 60)
        self.assertEqual(res.steps[0].wait_ms, 80)
        self.assertEqual(res.steps[1].buttons, [0xA5, 0xD3])
        self.assertEqual(res.steps[1].hold_ms, 50)

    def test_calibration_guards_and_vid_pid_fw_invalidation(self) -> None:
        idle = [TelemetrySample(buttons_byte4=0x00, buttons_byte6=0x08, lt=0, rt=0)]
        bindings: dict[int, ButtonBinding] = {}

        # 0 bits changed -> rejected
        b0, err0 = detect_button_binding(0xA0, idle, idle, bindings)
        self.assertIsNone(b0)
        self.assertIn("ningún bit", (err0 or "").lower())

        # >1 bit changed on standard button -> rejected
        b_multi, err_m = detect_button_binding(
            0xA0, idle, [TelemetrySample(buttons_byte4=0x30, buttons_byte6=0x08)], bindings
        )
        self.assertIsNone(b_multi)
        self.assertIn("múltiples bits", (err_m or "").lower())

        # Valid A (bit 4)
        ba, erra = detect_button_binding(
            0xA0, idle, [TelemetrySample(buttons_byte4=0x10, buttons_byte6=0x08)], bindings
        )
        self.assertIsNone(erra)
        assert ba is not None
        bindings[0xA0] = ba

        # Duplicate bit rejected cleanly in Spanish
        b_dup, err_dup = detect_button_binding(
            0xA1, idle, [TelemetrySample(buttons_byte4=0x10, buttons_byte6=0x08)], bindings
        )
        self.assertIsNone(b_dup)
        self.assertIn("ya está asignado", (err_dup or "").lower())

        # D-pad hat nibble: 1 bit (0x08->0x00) followed by 2 bits (0x08->0x04) upgrades safely
        bu, erru = detect_button_binding(
            0xD3, idle, [TelemetrySample(buttons_byte6=0x00)], bindings
        )
        self.assertIsNone(erru)
        assert bu is not None
        bindings[0xD3] = bu
        bd, errd = detect_button_binding(
            0xD4, idle, [TelemetrySample(buttons_byte6=0x04)], bindings
        )
        self.assertIsNone(errd)
        assert bd is not None
        bindings[0xD4] = bd
        self.assertEqual(bindings[0xD3].kind, "hat_nibble")
        self.assertEqual(bindings[0xD4].kind, "hat_nibble")
        self.assertEqual(bindings[0xD3].pressed_val, 0x00)
        self.assertEqual(bindings[0xD4].pressed_val, 0x04)

        # CalibrationStore persistence + VID/PID/fw_label mismatch check
        with tempfile.TemporaryDirectory() as tmp:
            store = CalibrationStore(pathlib.Path(tmp))
            cal = CalibrationProfile(
                vid=0x11C0, pid=0x5505, fw_label="HW/FW 01.02.03", bindings=bindings
            )
            store.save(cal)
            loaded = store.load()
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.matches_device(0x11C0, 0x5505, "HW/FW 01.02.03"), (True, None))
            self.assertFalse(loaded.matches_device(0x11C0, 0x5505, "HW/FW 02.00.00")[0])
            self.assertFalse(loaded.matches_device(0x045E, 0x028E, "HW/FW 01.02.03")[0])

    def test_end_to_end_calibration_and_recording_via_demo_telemetry_without_device_writes(self) -> None:
        transports: list[DemoTransport] = []

        def make_tr(path: str) -> DemoTransport:
            tr = DemoTransport(path=path, emit_telemetry=False)
            transports.append(tr)
            return tr

        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=demo_scan,
                transport_factory=make_tr,
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            mgr = StudioStateManager(session=sess, logs_dir=pathlib.Path(tmp) / "logs")
            try:
                mgr.reconnect()
                tr = transports[-1]
                # Queue idle telemetry so calibration_start reads clean resting frames
                for _ in range(4):
                    tr.inject_telemetry(TelemetrySample(buttons_byte4=0, buttons_byte5=0, buttons_byte6=0))
                mgr.calibration_start()

                # Calibrate A (bit 0x10) and B (bit 0x20) via real telemetry queue
                for _ in range(5):
                    tr.inject_telemetry(TelemetrySample(buttons_byte4=0x10))
                mgr.calibration_capture(0xA0, duration_ms=600)

                for _ in range(5):
                    tr.inject_telemetry(TelemetrySample(buttons_byte4=0x20))
                mgr.calibration_capture(0xA1, duration_ms=600)

                mgr.calibration_finish()
                self.assertTrue((pathlib.Path(tmp) / "backups" / "calibration.json").is_file())

                tx_before = len(tr.tx_packets)
                mgr.start_macro_recording(0x01)
                tr.inject_telemetry(TelemetrySample(buttons_byte4=0x10))
                tr.inject_telemetry(TelemetrySample(buttons_byte4=0x30))
                tr.inject_telemetry(TelemetrySample(buttons_byte4=0x00))
                import time

                time.sleep(0.065)
                tr.inject_telemetry(TelemetrySample(buttons_byte4=0x20))
                time.sleep(0.015)
                tr.inject_telemetry(TelemetrySample(buttons_byte4=0x00))
                time.sleep(0.015)

                rec_out = mgr.stop_macro_recording()
                self.assertEqual(len(rec_out["steps"]), 2)
                self.assertEqual(rec_out["steps"][0]["buttons"], [0xA0, 0xA1])
                self.assertEqual(rec_out["steps"][1]["buttons"], [0xA1])
                self.assertGreaterEqual(rec_out["max_gap_ms"], 50.0)
                self.assertGreaterEqual(rec_out["gap_count"], 1)
                self.assertIn("Se detectaron huecos de", rec_out["warning"])
                self.assertIn("los tiempos pueden ser inexactos", rec_out["warning"])

                # Recording MUST NOT write CMD_SET_MACRO or CMD_SAVE_FLASH automatically
                new_cmds = [p[2] for p in tr.tx_packets[tx_before:]]
                self.assertNotIn(CMD_SET_MACRO, new_cmds)
                self.assertNotIn(CMD_SAVE_FLASH, new_cmds)

                # Verify new calibration & recording HTTP routes enforce token & JSON guards
                import http.client
                import json
                import threading
                from d10_configurator.server import StudioHTTPServer

                srv = StudioHTTPServer(state=mgr, auth_token="rec-tok")
                th = threading.Thread(target=srv.serve_forever, daemon=True)
                th.start()
                port = srv.server_address[1]
                try:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    conn.request("GET", "/api/calibration")
                    r1 = conn.getresponse()
                    r1.read()
                    self.assertEqual(r1.status, 403)
                    conn.close()

                    conn2 = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    conn2.request(
                        "POST",
                        "/api/macro_record/start",
                        body=b"{}",
                        headers={"Content-Type": "application/json"},
                    )
                    r2 = conn2.getresponse()
                    r2.read()
                    self.assertEqual(r2.status, 403)
                    conn2.close()

                    conn3 = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    conn3.request(
                        "GET",
                        "/api/calibration",
                        headers={"X-Studio-Token": "rec-tok"},
                    )
                    r3 = conn3.getresponse()
                    r3.read()
                    self.assertEqual(r3.status, 200)
                    conn3.close()

                    # Calibration endpoints via HTTP without samples use session telemetry and
                    # safely ignore spurious client samples if supplied for compatibility.
                    conn4 = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    conn4.request(
                        "POST",
                        "/api/calibration/start",
                        body=json.dumps({"phase": "reposo", "duration_ms": 150, "idle_samples": [{"b4": 0xFF}]}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Studio-Token": "rec-tok"},
                    )
                    r4 = conn4.getresponse()
                    r4.read()
                    self.assertEqual(r4.status, 200)
                    conn4.close()

                    for _ in range(5):
                        tr.inject_telemetry(TelemetrySample(buttons_byte4=0x40))
                    conn5 = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    conn5.request(
                        "POST",
                        "/api/calibration/capture",
                        body=json.dumps(
                            {
                                "button_code": 0xA2,
                                "duration_ms": 500,
                                "active_samples": [{"b4": 0x01}],  # must be ignored
                            }
                        ).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Studio-Token": "rec-tok"},
                    )
                    r5 = conn5.getresponse()
                    b5 = json.loads(r5.read().decode("utf-8"))
                    self.assertEqual(r5.status, 200)
                    # Bit bound MUST come from session telemetry (0x40), not ignored client sample (0x01)
                    self.assertEqual(b5["binding"]["mask"], 0x40)
                    conn5.close()
                finally:
                    srv.shutdown()
                    srv.server_close()
            finally:
                mgr.stop()

    def test_recording_quality_metrics_with_and_without_60ms_gap(self) -> None:
        # Pure timestamp evaluation: clean 10ms stream (no gaps) vs 60ms gap
        clean_frames = [(i * 0.010, TelemetrySample()) for i in range(10)]
        q_clean = analyze_recording_quality(clean_frames)
        self.assertEqual(q_clean["sample_rate_hz"], 100.0)
        self.assertEqual(q_clean["max_gap_ms"], 10.0)
        self.assertEqual(q_clean["gap_count"], 0)
        self.assertFalse(q_clean["has_gaps"])
        self.assertIsNone(q_clean["warning"])

        gapped_frames = [
            (0.000, TelemetrySample()),
            (0.010, TelemetrySample()),
            (0.070, TelemetrySample()),  # 60ms gap
            (0.080, TelemetrySample()),
        ]
        q_gap = analyze_recording_quality(gapped_frames)
        self.assertEqual(q_gap["max_gap_ms"], 60.0)
        self.assertEqual(q_gap["gap_count"], 1)
        self.assertTrue(q_gap["has_gaps"])
        self.assertEqual(q_gap["warning"], "Se detectaron huecos de 60 ms; los tiempos pueden ser inexactos")

        # Integration via DemoTransport & StudioStateManager with uniform queue (no >20ms gaps)
        # and simulated 60ms queue gap
        transports: list[DemoTransport] = []
        with tempfile.TemporaryDirectory() as tmp:
            sess = ControllerSession(
                scan_fn=demo_scan,
                transport_factory=lambda p: (transports.append(DemoTransport(p, emit_telemetry=False)), transports[-1])[1],
                backups_dir=pathlib.Path(tmp) / "backups",
            )
            mgr = StudioStateManager(session=sess, logs_dir=pathlib.Path(tmp) / "logs")
            try:
                mgr.reconnect()
                tr = transports[-1]
                tr.inject_telemetry(TelemetrySample())
                mgr.calibration_start(duration_ms=100)
                tr.inject_telemetry(TelemetrySample(buttons_byte4=0x10))
                mgr.calibration_capture(0xA0, duration_ms=300)
                mgr.calibration_finish()

                # 1. Queue without gaps (>20ms): monotonic step 10ms pushed smoothly via _telem_queue
                mgr.start_macro_recording(0x01)
                with sess._sample_lock:
                    base_t = mgr._recording_started_at + 0.001
                    for idx, b4 in enumerate((0x10, 0x10, 0x00, 0x00, 0x10, 0x00)):
                        sess._telem_seq += 1
                        sess._telem_queue.append((sess._telem_seq, base_t + idx * 0.010, TelemetrySample(buttons_byte4=b4)))
                out_ok = mgr.stop_macro_recording()
                self.assertEqual(out_ok["gap_count"], 0)
                self.assertLessEqual(out_ok["max_gap_ms"], 20.0)
                self.assertEqual(out_ok["sample_rate_hz"], 100.0)
                self.assertIsNone(out_ok["quality_warning"])

                # 2. Queue WITH simulated 60ms gap
                mgr.start_macro_recording(0x01)
                with sess._sample_lock:
                    base_t2 = mgr._recording_started_at + 0.001
                    for offset, b4 in ((0.000, 0x10), (0.010, 0x10), (0.070, 0x00), (0.080, 0x00)):
                        sess._telem_seq += 1
                        sess._telem_queue.append((sess._telem_seq, base_t2 + offset, TelemetrySample(buttons_byte4=b4)))
                out_gap = mgr.stop_macro_recording()
                self.assertEqual(out_gap["gap_count"], 1)
                self.assertEqual(out_gap["max_gap_ms"], 60.0)
                self.assertIn("Se detectaron huecos de 60 ms; los tiempos pueden ser inexactos", out_gap["warning"])
            finally:
                mgr.stop()


class TelemetryClockTests(unittest.TestCase):
    def test_telemetry_clock_resolves_sub_millisecond_steps(self) -> None:
        # Regression: time.monotonic() on Windows < Python 3.13 ticks every ~15.6 ms,
        # which merged 500 Hz samples onto one timestamp and split recorded chords.
        from d10_configurator.session import telemetry_clock

        deltas = []
        prev = telemetry_clock()
        while len(deltas) < 20:
            cur = telemetry_clock()
            if cur != prev:
                deltas.append(cur - prev)
                prev = cur
        self.assertLess(min(deltas), 0.001)


if __name__ == "__main__":
    unittest.main()
