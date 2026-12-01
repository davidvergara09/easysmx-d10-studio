"""Unit tests for EasySMX D10 protocol codec, safety guards, and mock client."""

from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.artwork import HAS_GUI_ARTWORK  # noqa: E402
from d10_configurator.protocol import (  # noqa: E402
    ALLOWED_COMMANDS,
    CMD_FACTORY_RESET,
    CMD_READ_ALL_CFG,
    CMD_READ_MACROS,
    CMD_READ_REMAPS,
    CMD_READ_RGB,
    CMD_SAVE_FLASH,
    CMD_SET_GYRO,
    CMD_SET_MACRO,
    CMD_SET_REMAP,
    CMD_SET_RGB_COLOR,
    CMD_SET_RGB_MODE,
    CMD_SET_STICK_ADV,
    CMD_SET_STICK_CURVES,
    CMD_SET_SYS_FLAG,
    CMD_SET_TRIGGER_BOUNDS,
    CMD_SET_TRIGGER_CURVE,
    CMD_STATUS,
    BackButtonMacro,
    ControllerProfile,
    D10Client,
    MacroStep,
    REPORT_ID_IN,
    REPORT_ID_OUT,
    REPORT_SIZE,
    RgbConfig,
    SafetyError,
    StickConfig,
    TriggerConfig,
    assert_packet_safe,
    build_tx_packet,
    decode_all_cfg,
    decode_macros,
    decode_remaps,
    decode_rgb,
    decode_status,
    decode_telemetry,
    encode_macro_clear,
    encode_macro_step,
    encode_remap,
    encode_rgb_color,
    encode_rgb_mode,
    encode_stick_adv,
    encode_trigger_bounds,
    encode_trigger_curve,
)


class MockTransport:
    def __init__(self, script=None) -> None:
        self.tx_packets: list[bytes] = []
        self.rx_queue: list[bytes] = list(script or [])
        self.closed = False

    def queue_reply(self, cmd: int, seq: int, body: bytes) -> None:
        frame = bytes([len(body) + 3, cmd]) + body + bytes([seq])
        self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))

    def write_report(self, packet64: bytes) -> None:
        assert_packet_safe(packet64)
        self.tx_packets.append(packet64)
        # Dynamic single ACK response for write commands if queue empty
        if not self.rx_queue:
            frame_len = packet64[1]
            cmd = packet64[2]
            seq = packet64[frame_len]
            if cmd == CMD_STATUS:
                self.queue_reply(cmd, seq, bytes([0x01, 0x01, 0x01, 0x55, 0x00]))
            else:
                self.queue_reply(cmd, seq, bytes([0x00]))

    def read_report(self, timeout_ms: int = 40):
        if self.rx_queue:
            return self.rx_queue.pop(0)
        return None

    def drain(self) -> int:
        # Preserve scripted non-telemetry messages ONLY if needed? Here drain drops stale telemetry
        kept = []
        dropped = 0
        for p in self.rx_queue:
            if p[0] == REPORT_ID_IN and p[1] == 0x1B and p[2] == 0x74:
                dropped += 1
            else:
                kept.append(p)
        self.rx_queue = kept
        return dropped

    def close(self) -> None:
        self.closed = True


class ProtocolTests(unittest.TestCase):
    def test_ota_packet_is_strictly_blocked(self) -> None:
        with self.assertRaises(SafetyError):
            build_tx_packet(0x53, [0x11, 0x00, 0x01], seq=1)
        with self.assertRaises(SafetyError):
            bad_pkt = bytes([0x05, 0x06, 0x53, 0x11, 0x00, 0x01, 0x02]).ljust(64, b"\x00")
            assert_packet_safe(bad_pkt)

    def test_frame_layout(self) -> None:
        pkt = build_tx_packet(CMD_STATUS, [0x00], seq=0x11)
        self.assertEqual(len(pkt), 64)
        self.assertEqual(pkt[:5], bytes([0x05, 0x04, 0x31, 0x00, 0x11]))

    def test_rgb_encoders_and_decoders(self) -> None:
        cmd_c, args_c = encode_rgb_color(0x12, 0x34, 0x56)
        self.assertEqual(cmd_c, CMD_SET_RGB_COLOR)
        self.assertEqual(args_c, [0x01, 0x01, 0x12, 0x34, 0x56])

        cmd_m, args_m = encode_rgb_mode(True, 80, 50, 0)
        self.assertEqual(cmd_m, CMD_SET_RGB_MODE)
        self.assertEqual(args_m, [0x01, 0x01, 80, 50, 0, 0])

        # Live hardware capture with Solid + 123456:
        raw_solid = bytes.fromhex("01 01 01 01 01 01 01 09 01 50 32 00 00 01 12 34 56")
        cfg_solid = decode_rgb(raw_solid)
        self.assertTrue(cfg_solid.enabled)
        self.assertEqual(cfg_solid.mode, 0)
        self.assertEqual(cfg_solid.brightness, 80)
        self.assertEqual(cfg_solid.speed, 50)
        self.assertTrue(cfg_solid.has_color)
        self.assertEqual((cfg_solid.r, cfg_solid.g, cfg_solid.b), (0x12, 0x34, 0x56))

        # Live hardware capture with Rainbow (no single color):
        raw_rainbow = bytes.fromhex("01 01 01 01 01 01 01 06 01 64 32 02 00 00")
        cfg_rainbow = decode_rgb(raw_rainbow, fallback_color=(1, 2, 3))
        self.assertEqual(cfg_rainbow.mode, 2)
        self.assertEqual(cfg_rainbow.brightness, 100)
        self.assertFalse(cfg_rainbow.has_color)
        self.assertEqual((cfg_rainbow.r, cfg_rainbow.g, cfg_rainbow.b), (1, 2, 3))

    def test_decode_live_remaps_and_cfg(self) -> None:
        raw_remap = bytes.fromhex(
            "36 00 a1 a1 00 a0 a0 00 a3 a3 00 a2 a2 00 a4 a4 00 a7 a7 00 a5 a5 "
            "00 a8 a8 00 d2 d2 00 d4 d4 00 d3 d3 00 d1 d1 00 a6 a6 00 a9 a9 00 "
            "ab ab 00 aa aa 00 01 a6 00 02 a1"
        )
        remaps = decode_remaps(raw_remap)
        self.assertEqual(len(remaps), 18)
        self.assertEqual(remaps[0x01], 0xA6)  # M1 -> L3
        self.assertEqual(remaps[0x02], 0xA1)  # M2 -> B
        self.assertEqual(remaps[0xA0], 0xA0)

        raw_cfg = bytes.fromhex(
            "18 a1 02 0c a0 02 0c a3 02 0c a2 02 0c a4 02 0c a7 02 0c a5 02 0c a8 02 0c "
            "12 08 5f 00 00 02 1e 1e 46 46 08 5f 00 00 02 1e 1e 46 46 "
            "25 00 0a 64 64 00 0a 64 64 00 0a 64 64 00 0a 64 64 00 "
            "00 64 00 a8 00 02 1e 1e 46 46 00 64 00 a8 00 02 1e 1e 46 46 "
            "02 64 64 "
            "09 00 00 00 00 00 00 a5 00 00"
        )
        prof = decode_all_cfg(raw_cfg)
        self.assertEqual(prof.left_stick.inner_deadzone, 10)
        self.assertEqual(prof.left_stick.outer_limit, 100)
        self.assertEqual(prof.left_trigger.min_deadzone, 8)
        self.assertEqual(prof.left_trigger.max_limit, 95)
        self.assertEqual((prof.rumble.left, prof.rumble.right), (100, 100))
        self.assertEqual(prof.turbos[0xA0].rate_hz, 12)
        self.assertEqual(prof.turbos[0xA0].mode, 2)

    def test_decode_macros_empty_and_populated(self) -> None:
        raw_empty = bytes.fromhex(
            "01 01 00 00 00 00 01 00 00 00 00 00 00 "
            "02 01 00 00 00 00 01 00 00 00 00 00 00"
        )
        macros = decode_macros(raw_empty)
        self.assertFalse(macros[0x01].active)
        self.assertFalse(macros[0x02].active)

        # Populated 2-step macro on M1 (A+LB hold 50 wait 20, X hold 100 wait 30)
        raw_pop = bytes([
            0x01, 0x02, 0, 0, 0, 0, 2,
            0x00, 0x00, 50, 0x00, 20, 2, 0xA0, 0xA4,
            0x01, 0x00, 100, 0x00, 30, 1, 0xA2,
            0x02, 0x01, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0,
        ])
        macros2 = decode_macros(raw_pop)
        self.assertTrue(macros2[0x01].active)
        self.assertEqual(macros2[0x01].trigger_mode, 2)
        self.assertEqual(len(macros2[0x01].steps), 2)
        self.assertEqual(macros2[0x01].steps[0].buttons, [0xA0, 0xA4])
        self.assertEqual(macros2[0x01].steps[0].hold_ms, 50)
        self.assertEqual(macros2[0x01].steps[0].wait_ms, 20)
        self.assertEqual(macros2[0x01].steps[1].buttons, [0xA2])
        self.assertFalse(macros2[0x02].active)

    def test_macro_and_stick_encoders(self) -> None:
        cmd, args = encode_macro_clear(0x01)
        pkt = build_tx_packet(cmd, args, seq=9)
        self.assertEqual(pkt[1], 11)  # frame_len >= 10
        self.assertEqual(args[2], 0xFF)

        cmd_s, args_s = encode_macro_step(
            0x02, 2, 0, MacroStep(buttons=[0xA0, 0xA7], hold_ms=300, wait_ms=40)
        )
        self.assertEqual(cmd_s, CMD_SET_MACRO)
        self.assertEqual(args_s[:7], [0x02, 2, 0, 0x01, 0x2C, 0x00, 0x28])
        self.assertEqual(args_s[7:], [0xA0, 0xA7])

        c_st, a_st = encode_stick_adv(
            0, StickConfig(inner_deadzone=12, outer_limit=98, invert_x=True, p1_x=25, p2_x=75, p1_y=20, p2_y=80)
        )
        self.assertEqual(c_st, CMD_SET_STICK_ADV)
        self.assertEqual(a_st, [0, 12, 98, 25, 75, 1, 12, 98, 20, 80, 0])

        c_tb, a_tb = encode_trigger_bounds(TriggerConfig(5, 90), TriggerConfig(10, 100))
        self.assertEqual((c_tb, a_tb), (CMD_SET_TRIGGER_BOUNDS, [5, 90, 10, 100]))

        c_tc, a_tc = encode_trigger_curve(1, TriggerConfig(p1_x=15, p1_y=25, p2_x=65, p2_y=85))
        self.assertEqual((c_tc, a_tc), (CMD_SET_TRIGGER_CURVE, [4, 0, 0, 15, 25, 65, 85]))

    def test_profile_json_roundtrip(self) -> None:
        prof = ControllerProfile()
        prof.remaps[0x01] = 0xA6
        prof.macros[0x02] = BackButtonMacro(
            button_code=0x02,
            trigger_mode=2,
            steps=[MacroStep(buttons=[0xA0, 0xA4], hold_ms=120, wait_ms=30)],
        )
        prof.rgb = RgbConfig(enabled=True, mode=0, brightness=75, speed=40, r=255, g=10, b=20, has_color=True)
        prof.left_stick.invert_y = True

        restored = ControllerProfile.from_json(prof.to_json())
        self.assertEqual(restored.remaps[0x01], 0xA6)
        self.assertTrue(restored.macros[0x02].active)
        self.assertEqual(restored.macros[0x02].steps[0].buttons, [0xA0, 0xA4])
        self.assertEqual((restored.rgb.r, restored.rgb.g, restored.rgb.b), (255, 10, 20))
        self.assertTrue(restored.left_stick.invert_y)

        # Cross-field bounds on sticks & triggers match encoder constraints
        constrained = ControllerProfile.from_json(
            '{"left_stick":{"inner_deadzone":45,"outer_limit":50},'
            '"left_trigger":{"min_deadzone":60,"max_limit":40}}'
        )
        self.assertEqual(constrained.left_stick.outer_limit, 55)
        self.assertEqual(constrained.left_trigger.max_limit, 65)

    def test_telemetry_decoder_and_mock_client(self) -> None:
        # Real hardware packet captured from MI_02 (bytes 15..26 = <6h IMU)
        raw_t = bytes.fromhex(
            "04 1b 74 06 00 10 01 00 00 80 40 c0 ff 20 80 d6 00 d3 ff 20 0d 08 00 0b 00 fe ff 00"
        ).ljust(64, b"\x00")
        t = decode_telemetry(raw_t)
        self.assertIsNotNone(t)
        assert t is not None
        self.assertEqual(t.buttons_byte4, 0x10)
        self.assertEqual(t.buttons_byte5, 0x01)
        self.assertEqual((t.lx, t.ly, t.rx, t.ry), (0x80, 0x40, 0xC0, 0xFF))
        self.assertEqual((t.lt, t.rt), (0x20, 0x80))
        self.assertEqual(t.imu_raw, (214, -45, 3360, 8, 11, -2))

        tr = MockTransport()
        client = D10Client(tr)
        st = client.read_status()
        self.assertEqual(st.battery_pct, 0x55)

        prof = ControllerProfile()
        prof.remaps[0x01] = 0xA6
        prof.left_stick = StickConfig(inner_deadzone=10, outer_limit=100, invert_x=False, invert_y=False, p1_x=30, p1_y=30, p2_x=70, p2_y=70)
        client.apply_full_profile_ram(prof)
        client.save_to_flash()
        cmds = [p[2] for p in tr.tx_packets]
        self.assertIn(CMD_SET_REMAP, cmds)
        self.assertIn(CMD_SET_RGB_MODE, cmds)
        self.assertIn(CMD_SET_STICK_ADV, cmds)
        self.assertNotIn(CMD_SET_STICK_CURVES, cmds)  # cmd 62 must NOT clobber stick config
        self.assertEqual(cmds[-1], CMD_SAVE_FLASH)

    def test_firmware_rgb_modes_and_cycle_speeds(self) -> None:
        import math
        from d10_configurator.artwork import compute_14_led_colors, rgb_cycle_seconds

        # Exact firmware cycle periods (`0x06940` + `0x13a34` on 10ms tick)
        self.assertAlmostEqual(rgb_cycle_seconds(1, 0), 6.00)
        self.assertAlmostEqual(rgb_cycle_seconds(1, 100), 2.00)
        self.assertAlmostEqual(rgb_cycle_seconds(2, 0), 18.00)
        self.assertAlmostEqual(rgb_cycle_seconds(2, 23), 15.24)
        self.assertAlmostEqual(rgb_cycle_seconds(2, 100), 6.00)
        self.assertAlmostEqual(rgb_cycle_seconds(3, 0), 13.20)
        self.assertAlmostEqual(rgb_cycle_seconds(3, 100), 1.20)

        # Mode 2 (Arcoíris): ALL 14 LEDs are identical solid color across R->Y->G->C->B->M
        rainbow_leds = compute_14_led_colors(RgbConfig(enabled=True, mode=2, brightness=100, speed=50), 0.0)
        self.assertEqual(len(set(rainbow_leds)), 1)
        self.assertEqual(rainbow_leds[0], (255, 0, 0))
        rainbow_yellow = compute_14_led_colors(RgbConfig(enabled=True, mode=2, brightness=100, speed=50), math.pi / 3.0)
        self.assertEqual(len(set(rainbow_yellow)), 1)
        self.assertEqual(rainbow_yellow[0], (255, 255, 0))

        # Mode 3 (Cascada): mirrored symmetric 7-LED rainbow wave across both grips (L[0..6] == R[7..13])
        wf_leds = compute_14_led_colors(RgbConfig(enabled=True, mode=3, brightness=100, speed=50), 0.0)
        self.assertEqual(
            wf_leds[:7],
            [(255, 0, 0), (255, 128, 0), (255, 255, 0), (128, 255, 0), (0, 255, 0), (0, 255, 128), (0, 255, 255)],
        )
        self.assertEqual(wf_leds[:7], wf_leds[7:])

    def test_command_whitelist_frame_integrity_and_factory_reset_guard(self) -> None:
        from test_session import FakeHotplugTransport

        # Unknown and unused commands must be blocked by ALLOWED_COMMANDS whitelist
        for forbidden_cmd in (0x99, CMD_SET_SYS_FLAG, CMD_SET_GYRO, CMD_SET_STICK_CURVES):
            self.assertNotIn(forbidden_cmd, ALLOWED_COMMANDS)
            with self.assertRaises(SafetyError):
                build_tx_packet(forbidden_cmd, [0x00], seq=1)

        # Invalid report ID, bad frame_len, or trailing non-zero padding must raise SafetyError
        with self.assertRaises(SafetyError):
            bad_rid = bytes([0x04, 0x04, CMD_STATUS, 0x00, 0x01]).ljust(REPORT_SIZE, b"\x00")
            assert_packet_safe(bad_rid)
        with self.assertRaises(SafetyError):
            bad_len = bytes([REPORT_ID_OUT, 0x02, CMD_STATUS, 0x00]).ljust(REPORT_SIZE, b"\x00")
            assert_packet_safe(bad_len)
        with self.assertRaises(SafetyError):
            dirty_tail = bytearray(build_tx_packet(CMD_STATUS, [0x00], seq=1))
            dirty_tail[20] = 0xFF
            assert_packet_safe(bytes(dirty_tail))

        # Generic xfer cannot invoke CMD_FACTORY_RESET; only D10Client.factory_reset() may
        tr = FakeHotplugTransport("fake")
        client = D10Client(tr)
        with self.assertRaises(SafetyError):
            client.xfer(CMD_FACTORY_RESET, [0x00])
        self.assertEqual(len(tr.tx_packets), 0)
        client.factory_reset()
        self.assertEqual(tr.tx_packets[-1][2], CMD_FACTORY_RESET)

        # Full workflow (apply_full_profile_ram + save_to_flash + read_profile) passes whitelist on every packet
        tr2 = FakeHotplugTransport("fake2")
        client2 = D10Client(tr2)
        prof = ControllerProfile()
        prof.remaps[0x01] = 0xA6
        prof.macros[0x02] = BackButtonMacro(0x02, 2, [MacroStep([0xA0, 0xA4], 60, 20)])
        prof.rgb = RgbConfig(enabled=True, mode=0, brightness=80, speed=40, r=10, g=20, b=30, has_color=True)
        prof.stick_swap_mode = 1

        restored_json = ControllerProfile.from_json(prof.to_json())
        self.assertEqual(restored_json.stick_swap_mode, 1)

        client2.apply_full_profile_ram(prof)
        client2.save_to_flash()
        _ = client2.read_profile()
        self.assertGreater(len(tr2.tx_packets), 20)
        for pkt in tr2.tx_packets:
            assert_packet_safe(pkt)
            self.assertIn(pkt[2], ALLOWED_COMMANDS)

    def test_rear_view_mirror_and_m1_m2_orientation(self) -> None:
        from d10_configurator.artwork import REAR_CONTROLS
        from d10_configurator.protocol import BUTTON_BY_KEY, CMD_SET_TURBO, encode_turbo

        # Codes remain 0x01=M1, 0x02=M2, while rear visual layout places M2/RT on left and M1/LT on right
        self.assertEqual(BUTTON_BY_KEY["M1"].code, 0x01)
        self.assertEqual(BUTTON_BY_KEY["M2"].code, 0x02)
        self.assertLess(REAR_CONTROLS["M2"][0], REAR_CONTROLS["M1"][0])
        self.assertLess(REAR_CONTROLS["RT"][0], REAR_CONTROLS["LT"][0])
        self.assertLess(REAR_CONTROLS["RB"][0], REAR_CONTROLS["LB"][0])

        svg_src = (pathlib.Path(__file__).resolve().parents[1] / "d10_configurator" / "web_ui" / "controller_svg.js").read_text(encoding="utf-8")
        rear_start = svg_src.index('data-view="rear"')
        rear_src = svg_src[rear_start:svg_src.index("</svg>", rear_start)]
        self.assertLess(rear_src.index("LOCK RT"), rear_src.index("LOCK LT"))
        self.assertLess(rear_src.index('data-ctrl="M2"'), rear_src.index('data-ctrl="M1"'))
        self.assertIn('data-trig="RT-rear"', rear_src)
        self.assertIn('data-trig="LT-rear"', rear_src)
        self.assertIn("LT: (s.b5 & 0x04) !== 0", svg_src)
        self.assertIn("RT: (s.b5 & 0x08) !== 0", svg_src)

        # Turbo rate up to 50 Hz matches firmware limits
        cmd, args = encode_turbo(0xA0, 1, 50)
        self.assertEqual(cmd, CMD_SET_TURBO)
        self.assertEqual(args, [0xA0, 1, 50])

    def test_decode_turbo_50hz_roundtrip(self) -> None:
        from d10_configurator.protocol import decode_all_cfg

        # cmd 119 arg=3 section layout: [turbo_len, (code, mode, rate_hz)...]
        turbo_sec = bytes([0xA0, 1, 50, 0xA1, 2, 12])
        prof = decode_all_cfg(bytes([len(turbo_sec)]) + turbo_sec)
        self.assertEqual(prof.turbos[0xA0].rate_hz, 50)
        self.assertEqual(prof.turbos[0xA0].mode, 1)
        self.assertEqual(prof.turbos[0xA1].mode, 2)

    def test_stick_swap_mode_and_gyro_raw_roundtrip_and_legacy_import(self) -> None:
        prof = ControllerProfile()
        prof.stick_swap_mode = 1
        prof.gyro_raw = (0x01, 0xA5, 0xFF)
        exported = prof.to_json()
        restored = ControllerProfile.from_json(exported)
        self.assertEqual(restored.stick_swap_mode, 1)
        self.assertEqual(restored.gyro_raw, (0x01, 0xA5, 0xFF))

        # Assumed 0..1 clamp for stick_swap_mode
        clamped = ControllerProfile.from_json('{"stick_swap_mode": 5}')
        self.assertEqual(clamped.stick_swap_mode, 1)

        # Legacy JSON missing stick_swap_mode and gyro_raw must default safely
        legacy = ControllerProfile.from_json('{"remaps": {"M1": "A"}}')
        self.assertEqual(legacy.stick_swap_mode, 0)
        self.assertEqual(legacy.gyro_raw, ())
        self.assertEqual(legacy.remaps[0x01], 0xA0)

    @unittest.skipUnless(HAS_GUI_ARTWORK, "Requiere Pillow y Tkinter")
    def test_gui_artwork_only_when_pillow_and_tk_installed(self) -> None:
        import tkinter as tk
        from d10_configurator.artwork import _D10ArtAssets

        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError:
            self.skipTest("Sin pantalla Tk disponible")
        try:
            assets = _D10ArtAssets()
            self.assertGreater(assets.front_base.width, 0)
            self.assertGreater(assets.rear_base.width, 0)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
