"""Stateful demo/simulation transport and telemetry generator for EasySMX D10.

Runs the full Studio stack without touching Windows HID APIs or real hardware.
Also provides the shared base transport used by FakeHotplugTransport in tests.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import math
import struct
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from .hid_win32 import DeviceDisconnectedError, DevicePresence
from .protocol import (
    BackButtonMacro,
    CMD_FACTORY_RESET,
    CMD_HW_INFO,
    CMD_READ_ALL_CFG,
    CMD_READ_MACROS,
    CMD_READ_REMAPS,
    CMD_READ_RGB,
    CMD_SAVE_FLASH,
    CMD_SET_MACRO,
    CMD_SET_REMAP,
    CMD_SET_RGB_COLOR,
    CMD_SET_RGB_MODE,
    CMD_SET_RUMBLE,
    CMD_SET_STICK_ADV,
    CMD_SET_TRIGGER_BOUNDS,
    CMD_SET_TRIGGER_CURVE,
    CMD_SET_TURBO,
    CMD_STATUS,
    CMD_TEST_RUMBLE,
    ControllerProfile,
    MacroStep,
    REPORT_ID_IN,
    REPORT_SIZE,
    RgbConfig,
    RumbleConfig,
    StickConfig,
    TURBO_BUTTON_CODES,
    TelemetrySample,
    TriggerConfig,
    TurboEntry,
    assert_packet_safe,
    clamp_int,
)

DEMO_HARDWARE_ID = "DEMO\\VID_11C0&PID_5505"
_DEFAULT_GYRO_RAW: Tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0xA5, 0, 0)
_DEFAULT_REMAPS: Dict[int, int] = {0xA0: 0xA0, 0xA1: 0xA1}
_CALIBRATION_DEFAULT_BUTTONS: Tuple[int, ...] = TURBO_BUTTON_CODES


def demo_scan() -> DevicePresence:
    """Return a synthetic D-Input DevicePresence without touching hid_win32/SetupAPI."""
    return DevicePresence(
        mode="dinput",
        mi02_path="demo",
        usb_instances=[DEMO_HARDWARE_ID],
    )


def encode_telemetry(sample: TelemetrySample) -> bytes:
    """Inverse of protocol.decode_telemetry: build a 64-byte 04 1B 74 ... report."""
    buf = bytearray(REPORT_SIZE)
    buf[0] = REPORT_ID_IN
    buf[1] = 0x1B
    buf[2] = 0x74
    buf[3] = 0x06
    buf[4] = 0x00
    buf[5] = int(sample.buttons_byte4) & 0xFF
    buf[6] = int(sample.buttons_byte5) & 0xFF
    buf[7] = int(sample.buttons_byte6) & 0xFF
    buf[8] = 0x00
    buf[9] = clamp_int(sample.lx, 0, 255)
    buf[10] = clamp_int(sample.ly, 0, 255)
    buf[11] = clamp_int(sample.rx, 0, 255)
    buf[12] = clamp_int(sample.ry, 0, 255)
    buf[13] = clamp_int(sample.lt, 0, 255)
    buf[14] = clamp_int(sample.rt, 0, 255)
    imu = list(sample.imu_raw[:6])
    while len(imu) < 6:
        imu.append(0)
    struct.pack_into(
        "<6h",
        buf,
        15,
        *(clamp_int(v, -32768, 32767) for v in imu),
    )
    return bytes(buf)


def _default_controller_profile() -> ControllerProfile:
    return ControllerProfile(
        remaps=dict(_DEFAULT_REMAPS),
        macros={
            0x01: BackButtonMacro(button_code=0x01, trigger_mode=1, steps=[]),
            0x02: BackButtonMacro(button_code=0x02, trigger_mode=1, steps=[]),
        },
        rgb=RgbConfig(
            enabled=True,
            mode=2,
            brightness=100,
            speed=50,
            r=0,
            g=115,
            b=255,
            has_color=False,
        ),
        left_stick=StickConfig(),
        right_stick=StickConfig(),
        left_trigger=TriggerConfig(),
        right_trigger=TriggerConfig(),
        rumble=RumbleConfig(left=100, right=100),
        turbos={
            code: TurboEntry(button_code=code, mode=2, rate_hz=12)
            for code in _CALIBRATION_DEFAULT_BUTTONS
        },
        stick_swap_mode=0,
        gyro_raw=_DEFAULT_GYRO_RAW,
    )


@dataclass
class DemoFlashStore:
    """Thread-safe Flash memory store that outlives USB disconnects in demo/tests."""

    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _banks: Dict[str, ControllerProfile] = field(default_factory=dict, init=False, repr=False)

    def load(self, bank_key: str) -> ControllerProfile:
        with self._lock:
            stored = self._banks.get(bank_key)
            if stored is None:
                stored = _default_controller_profile()
                self._banks[bank_key] = copy.deepcopy(stored)
            return copy.deepcopy(stored)

    def save(self, bank_key: str, profile: ControllerProfile) -> None:
        with self._lock:
            self._banks[bank_key] = copy.deepcopy(profile)

    def reset(self, bank_key: str) -> ControllerProfile:
        with self._lock:
            fresh = _default_controller_profile()
            self._banks[bank_key] = copy.deepcopy(fresh)
            return copy.deepcopy(fresh)


def _encode_cfg_payload(prof: ControllerProfile) -> bytes:
    """Serialize ControllerProfile into the cmd 119 (arg=3) section format."""
    turbo_bytes = bytearray()
    ordered_turbo_codes: List[int] = [0xA1, 0xA0, 0xA3, 0xA2, 0xA4, 0xA7, 0xA5, 0xA8]
    for c in prof.turbos:
        if c not in ordered_turbo_codes:
            ordered_turbo_codes.append(c)
    for code in ordered_turbo_codes:
        entry = prof.turbos.get(code)
        if entry is None:
            continue
        turbo_bytes.extend(
            (
                code & 0xFF,
                clamp_int(entry.mode, 0, 2),
                clamp_int(entry.rate_hz, 1, 50),
            )
        )

    def _trig_block(t: TriggerConfig) -> bytes:
        t_min = clamp_int(t.min_deadzone, 0, 80)
        t_max = clamp_int(t.max_limit, max(t_min + 5, 20), 100)
        return bytes(
            [
                t_min,
                t_max,
                0x00,
                0x00,
                clamp_int(t.curve_type, 0, 10),
                clamp_int(t.p1_x, 0, 100),
                clamp_int(t.p1_y, 0, 100),
                clamp_int(t.p2_x, 0, 100),
                clamp_int(t.p2_y, 0, 100),
            ]
        )

    trig_bytes = _trig_block(prof.left_trigger) + _trig_block(prof.right_trigger)

    def _stick_axes(s: StickConfig) -> Tuple[int, int, int, int, int, int, int, int]:
        dz = clamp_int(s.inner_deadzone, 0, 50)
        outer = clamp_int(s.outer_limit, max(dz + 10, 50), 100)
        inv_x = 1 if s.invert_x else 0
        inv_y = 1 if s.invert_y else 0
        return (dz, outer, outer, inv_x, dz, outer, outer, inv_y)

    def _stick_ext(s: StickConfig) -> bytes:
        return bytes(
            [
                0x00,
                0x64,
                0x00,
                0xA8,
                0x00,
                clamp_int(s.curve_type, 0, 10),
                clamp_int(s.p1_x, 0, 100),
                clamp_int(s.p1_y, 0, 100),
                clamp_int(s.p2_x, 0, 100),
                clamp_int(s.p2_y, 0, 100),
            ]
        )

    stick_bytes = bytes(
        [
            clamp_int(prof.stick_swap_mode, 0, 1),
            *_stick_axes(prof.left_stick),
            *_stick_axes(prof.right_stick),
        ]
    ) + _stick_ext(prof.left_stick) + _stick_ext(prof.right_stick)

    rumble_bytes = bytes(
        [
            clamp_int(prof.rumble.left, 0, 100),
            clamp_int(prof.rumble.right, 0, 100),
        ]
    )
    gyro_bytes = bytes(clamp_int(v, 0, 255) for v in prof.gyro_raw)

    out = bytearray()
    for sec in (turbo_bytes, trig_bytes, stick_bytes, rumble_bytes, gyro_bytes):
        out.append(len(sec) & 0xFF)
        out.extend(sec)
    return bytes(out)


def _encode_rgb_payload(rgb: RgbConfig) -> bytes:
    prefix = b"\x01\x01\x01\x01\x01\x01\x01"
    on = 1 if rgb.enabled else 0
    bright = clamp_int(rgb.brightness, 0, 100)
    speed = clamp_int(rgb.speed, 0, 100)
    mode = clamp_int(rgb.mode, 0, 3)
    if mode in (0, 1):
        return prefix + bytes(
            [
                0x09,
                on,
                bright,
                speed,
                mode,
                0x00,
                0x01,
                clamp_int(rgb.r, 0, 255),
                clamp_int(rgb.g, 0, 255),
                clamp_int(rgb.b, 0, 255),
            ]
        )
    return prefix + bytes([0x06, on, bright, speed, mode, 0x00, 0x00])


def _encode_remaps_payload(remaps: Dict[int, int]) -> bytes:
    body = bytearray()
    items = list(remaps.items())[:18]
    for src, dst in items:
        body.extend((0x00, src & 0xFF, dst & 0xFF))
    return bytes([len(body) & 0xFF]) + bytes(body)


def _encode_macros_payload(macros: Dict[int, BackButtonMacro]) -> bytes:
    out = bytearray()
    for code in (0x01, 0x02):
        macro = macros.get(code, BackButtonMacro(button_code=code))
        trig = clamp_int(macro.trigger_mode, 0, 2)
        steps = macro.steps[:16]
        if not steps:
            # Mirror live hardware dummy zero step when macro slot is empty
            out.extend((code, trig, 0x00, 0x00, 0x00, 0x00, 0x01))
            out.extend((0x00, 0x00, 0x00, 0x00, 0x00, 0x00))
            continue
        out.extend((code, trig, 0x00, 0x00, 0x00, 0x00, len(steps) & 0xFF))
        for st in steps:
            hold = clamp_int(st.hold_ms, 10, 65000)
            wait = clamp_int(st.wait_ms, 10, 65000)
            btns = [b & 0xFF for b in st.buttons if (b & 0xFF) != 0][:10]
            out.extend(
                (
                    0x00,
                    (hold >> 8) & 0xFF,
                    hold & 0xFF,
                    (wait >> 8) & 0xFF,
                    wait & 0xFF,
                    len(btns) & 0xFF,
                    *btns,
                )
            )
    return bytes(out)


class DemoTransport:
    """Stateful HID transport mockup for --demo mode and unit tests.

    Maintains separate RAM and Flash configuration state, validates every
    outbound packet with ``assert_packet_safe``, optionally injects a
    mid-transfer disconnect (``fail_after_packets``), and optionally streams
    ~60 Hz simulated telemetry via ``encode_telemetry``.
    """

    def __init__(
        self,
        path: str = "demo",
        *,
        flash_store: Optional[DemoFlashStore] = None,
        flash_bank_key: Optional[str] = None,
        fail_writes: bool = False,
        fail_after_packets: Optional[int] = None,
        emit_telemetry: bool = False,
        telemetry_override: Optional[Callable[[float], TelemetrySample]] = None,
        battery_pct: int = 100,
        fw_bytes: Tuple[int, int, int] = (0x01, 0x02, 0x03),
    ) -> None:
        self.path = path
        self.flash_store = flash_store if flash_store is not None else DemoFlashStore()
        self.flash_bank_key = flash_bank_key or path
        self.fail_writes = fail_writes
        self.fail_after_packets = fail_after_packets
        self.emit_telemetry = emit_telemetry
        self.telemetry_override = telemetry_override
        self.battery_pct = clamp_int(battery_pct, 0, 100)
        self.fw_bytes = (
            fw_bytes[0] & 0xFF,
            fw_bytes[1] & 0xFF,
            fw_bytes[2] & 0xFF,
        )

        self.closed = False
        self._broken = False
        self.tx_packets: List[bytes] = []
        self.rx_queue: List[bytes] = []
        self._tx_count = 0
        self._state_lock = threading.Lock()
        self.ram_profile: ControllerProfile = self.flash_store.load(self.flash_bank_key)
        self.last_rumble_test: Optional[Tuple[int, int, int]] = None
        self._start_t = time.monotonic()
        self._next_telem_due = self._start_t
        self._scripted_telem: List[bytes] = []

    @property
    def is_alive(self) -> bool:
        return not self.closed and not self._broken

    def inject_telemetry(self, sample: TelemetrySample) -> None:
        """Queue a custom TelemetrySample report (helper for demo/recording tests)."""
        rep = encode_telemetry(sample)
        with self._state_lock:
            self._scripted_telem.append(rep)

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

    def _handle_command_locked(self, cmd: int, args: List[int], seq: int) -> None:
        sub = args[0] if args else 0
        if cmd == CMD_STATUS:
            frame = bytes([8, cmd, 0x01, 0x01, 0x01, self.battery_pct, 0x00, seq])
            self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))
        elif cmd == CMD_HW_INFO:
            frame = bytes([6, cmd, *self.fw_bytes, seq])
            self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))
        elif cmd == CMD_READ_RGB:
            self._queue_multi(cmd, sub, False, _encode_rgb_payload(self.ram_profile.rgb), seq)
        elif cmd == CMD_READ_ALL_CFG:
            self._queue_multi(cmd, sub, True, _encode_cfg_payload(self.ram_profile), seq)
        elif cmd == CMD_READ_REMAPS:
            self._queue_multi(cmd, sub, False, _encode_remaps_payload(self.ram_profile.remaps), seq)
        elif cmd == CMD_READ_MACROS:
            self._queue_multi(cmd, sub, True, _encode_macros_payload(self.ram_profile.macros), seq)
        elif cmd == CMD_SET_RGB_COLOR and len(args) >= 5:
            self.ram_profile.rgb.r = clamp_int(args[2], 0, 255)
            self.ram_profile.rgb.g = clamp_int(args[3], 0, 255)
            self.ram_profile.rgb.b = clamp_int(args[4], 0, 255)
            self.ram_profile.rgb.has_color = True
            self._ack(cmd, seq)
        elif cmd == CMD_SET_RGB_MODE and len(args) >= 5:
            self.ram_profile.rgb.enabled = args[1] != 0
            self.ram_profile.rgb.brightness = clamp_int(args[2], 0, 100)
            self.ram_profile.rgb.speed = clamp_int(args[3], 0, 100)
            self.ram_profile.rgb.mode = clamp_int(args[4], 0, 3)
            self.ram_profile.rgb.has_color = self.ram_profile.rgb.mode in (0, 1)
            self._ack(cmd, seq)
        elif cmd == CMD_SET_REMAP and len(args) >= 2:
            self.ram_profile.remaps[args[0] & 0xFF] = args[1] & 0xFF
            self._ack(cmd, seq)
        elif cmd == CMD_SET_MACRO and len(args) >= 3:
            back_btn = args[0] & 0xFF
            if back_btn in (0x01, 0x02):
                if args[1] == 0x00 and args[2] == 0xFF:
                    self.ram_profile.macros[back_btn] = BackButtonMacro(
                        button_code=back_btn, trigger_mode=1, steps=[]
                    )
                elif len(args) >= 8:
                    trig_mode = clamp_int(args[1], 0, 2)
                    step_idx = args[2] & 0xFF
                    if 0 <= step_idx <= 15:
                        hold_ms = clamp_int((args[3] << 8) | args[4], 10, 65000)
                        wait_ms = clamp_int((args[5] << 8) | args[6], 10, 65000)
                        btns = [b & 0xFF for b in args[7:] if (b & 0xFF) != 0][:10]
                        if btns:
                            macro = self.ram_profile.macros.setdefault(
                                back_btn, BackButtonMacro(button_code=back_btn)
                            )
                            macro.trigger_mode = trig_mode
                            while len(macro.steps) <= step_idx:
                                macro.steps.append(
                                    MacroStep(buttons=list(btns), hold_ms=hold_ms, wait_ms=wait_ms)
                                )
                            macro.steps[step_idx] = MacroStep(
                                buttons=btns, hold_ms=hold_ms, wait_ms=wait_ms
                            )
            self._ack(cmd, seq)
        elif cmd == CMD_SET_STICK_ADV and len(args) >= 11:
            side = clamp_int(args[0], 0, 1)
            dz = clamp_int(args[1], 0, 50)
            outer = clamp_int(args[2], max(dz + 10, 50), 100)
            target = self.ram_profile.left_stick if side == 0 else self.ram_profile.right_stick
            target.inner_deadzone = dz
            target.outer_limit = outer
            target.p1_x = clamp_int(args[3], 0, 100)
            target.p2_x = clamp_int(args[4], 0, 100)
            target.invert_x = args[5] != 0
            target.p1_y = clamp_int(args[8], 0, 100)
            target.p2_y = clamp_int(args[9], 0, 100)
            target.invert_y = args[10] != 0
            self._ack(cmd, seq)
        elif cmd == CMD_SET_TRIGGER_BOUNDS and len(args) >= 4:
            lt_min = clamp_int(args[0], 0, 80)
            lt_max = clamp_int(args[1], max(lt_min + 5, 20), 100)
            rt_min = clamp_int(args[2], 0, 80)
            rt_max = clamp_int(args[3], max(rt_min + 5, 20), 100)
            self.ram_profile.left_trigger.min_deadzone = lt_min
            self.ram_profile.left_trigger.max_limit = lt_max
            self.ram_profile.right_trigger.min_deadzone = rt_min
            self.ram_profile.right_trigger.max_limit = rt_max
            self._ack(cmd, seq)
        elif cmd == CMD_SET_TRIGGER_CURVE and len(args) >= 7:
            target = (
                self.ram_profile.left_trigger if args[0] == 3 else self.ram_profile.right_trigger
            )
            target.p1_x = clamp_int(args[3], 0, 100)
            target.p1_y = clamp_int(args[4], 0, 100)
            target.p2_x = clamp_int(args[5], 0, 100)
            target.p2_y = clamp_int(args[6], 0, 100)
            self._ack(cmd, seq)
        elif cmd == CMD_SET_RUMBLE and len(args) >= 2:
            self.ram_profile.rumble = RumbleConfig(
                left=clamp_int(args[0], 0, 100),
                right=clamp_int(args[1], 0, 100),
            )
            self._ack(cmd, seq)
        elif cmd == CMD_TEST_RUMBLE and len(args) >= 3:
            self.last_rumble_test = (args[0] & 0xFF, args[1] & 0xFF, args[2] & 0x03)
            self._ack(cmd, seq)
        elif cmd == CMD_SET_TURBO and len(args) >= 3:
            code = args[0] & 0xFF
            self.ram_profile.turbos[code] = TurboEntry(
                button_code=code,
                mode=clamp_int(args[1], 0, 2),
                rate_hz=clamp_int(args[2], 1, 50),
            )
            self._ack(cmd, seq)
        elif cmd == CMD_SAVE_FLASH:
            self.flash_store.save(self.flash_bank_key, self.ram_profile)
            self._ack(cmd, seq)
        elif cmd == CMD_FACTORY_RESET:
            self.ram_profile = self.flash_store.reset(self.flash_bank_key)
            self._ack(cmd, seq)
        else:
            self._ack(cmd, seq)

    def _ack(self, cmd: int, seq: int) -> None:
        frame = bytes([4, cmd, 0x00, seq])
        self.rx_queue.append((bytes([REPORT_ID_IN]) + frame).ljust(REPORT_SIZE, b"\x00"))

    def write_report(self, packet64: bytes) -> None:
        if self.closed or self._broken:
            raise DeviceDisconnectedError("Dispositivo desconectado (WinError 1167)")
        assert_packet_safe(packet64)
        self._tx_count += 1
        if self.fail_writes:
            self._broken = True
            raise DeviceDisconnectedError("Mando cambiado a X-Input (WinError 1167)")
        if (
            self.fail_after_packets is not None
            and self.fail_after_packets > 0
            and self._tx_count == self.fail_after_packets
        ):
            # Raise once without breaking transport link so ControllerSession can
            # execute automatic RAM rollback via subsequent writes.
            self.fail_after_packets = None
            raise DeviceDisconnectedError(
                f"Fallo simulado en paquete #{self._tx_count} (--demo-fail-after)"
            )
        self.tx_packets.append(packet64)
        frame_len = packet64[1]
        cmd = packet64[2]
        seq = packet64[frame_len]
        args = list(packet64[3:frame_len])
        with self._state_lock:
            self._handle_command_locked(cmd, args, seq)

    def _build_synthetic_telemetry(self, now: float) -> bytes:
        elapsed = now - self._start_t
        if self.telemetry_override is not None:
            return encode_telemetry(self.telemetry_override(elapsed))
        w = 2.0 * math.pi * 0.45
        lx = clamp_int(round(128 + 110 * math.cos(w * elapsed)), 0, 255)
        ly = clamp_int(round(128 + 110 * math.sin(w * elapsed)), 0, 255)
        rx = clamp_int(round(128 + 95 * math.sin(1.3 * w * elapsed)), 0, 255)
        ry = clamp_int(round(128 + 95 * math.cos(1.3 * w * elapsed)), 0, 255)
        lt = clamp_int(round(127.5 * (1.0 - math.cos(1.7 * elapsed))), 0, 255)
        rt = clamp_int(round(127.5 * (1.0 - math.cos(1.7 * elapsed + math.pi))), 0, 255)
        ax = int(round(1800 * math.sin(1.2 * elapsed)))
        ay = int(round(1400 * math.cos(1.5 * elapsed)))
        az = int(round(16384 + 900 * math.sin(0.8 * elapsed)))
        gx = int(round(650 * math.cos(2.1 * elapsed)))
        gy = int(round(500 * math.sin(1.9 * elapsed)))
        gz = int(round(400 * math.sin(2.5 * elapsed)))
        # Pulse one button bit every ~3s so idle rests cleanly between pulses
        b4 = 0x01 if (elapsed % 3.0) < 0.30 else 0x00
        return encode_telemetry(
            TelemetrySample(
                buttons_byte4=b4,
                buttons_byte5=0,
                buttons_byte6=0,
                lx=lx,
                ly=ly,
                rx=rx,
                ry=ry,
                lt=lt,
                rt=rt,
                imu_raw=(ax, ay, az, gx, gy, gz),
            )
        )

    def read_report(self, timeout_ms: int = 40) -> Optional[bytes]:
        if self.closed or self._broken:
            raise DeviceDisconnectedError("Dispositivo desconectado (WinError 1167)")
        with self._state_lock:
            if self.rx_queue:
                return self.rx_queue.pop(0)
            if self._scripted_telem:
                return self._scripted_telem.pop(0)

        if not self.emit_telemetry:
            return None

        now = time.monotonic()
        if now < self._next_telem_due:
            wait_s = min(max(0.0, timeout_ms / 1000.0), self._next_telem_due - now)
            if wait_s > 0:
                time.sleep(wait_s)
            now = time.monotonic()
            with self._state_lock:
                if self.rx_queue:
                    return self.rx_queue.pop(0)
                if self._scripted_telem:
                    return self._scripted_telem.pop(0)
            if self.closed or self._broken:
                raise DeviceDisconnectedError("Dispositivo desconectado (WinError 1167)")
            if now < self._next_telem_due:
                return None

        self._next_telem_due = max(now, self._next_telem_due) + (1.0 / 60.0)
        return self._build_synthetic_telemetry(now)

    def drain(self) -> int:
        with self._state_lock:
            n = len(self.rx_queue) + len(self._scripted_telem)
            self.rx_queue.clear()
            self._scripted_telem.clear()
            return n

    def close(self) -> None:
        self.closed = True


def make_demo_transport_factory(
    *,
    fail_after_packets: Optional[int] = None,
    emit_telemetry: bool = True,
    flash_store: Optional[DemoFlashStore] = None,
) -> Callable[[str], DemoTransport]:
    """Create a transport_factory sharing one Flash bank across reconnects."""
    store = flash_store if flash_store is not None else DemoFlashStore()
    fail_armed = {"pending": True}

    def _factory(path: str) -> DemoTransport:
        # Apply fail_after_packets on the active session so rollback testing works
        # immediately when user triggers apply/save, while subsequent reconnect
        # recovers cleanly unless re-armed.
        limit = fail_after_packets if fail_armed["pending"] else None
        fail_armed["pending"] = False
        return DemoTransport(
            path=path,
            flash_store=store,
            flash_bank_key="demo",
            fail_after_packets=limit,
            emit_telemetry=emit_telemetry,
        )

    return _factory
