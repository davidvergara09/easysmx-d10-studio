"""Pure protocol definitions, encoders, decoders, and safety guards for EasySMX D10.

All wire formats in this module are derived directly from the controller firmware
disassembly (`VID_11C0&PID_5505`, `MI_02`, UsagePage `0xFFA0`, Report ID `5` Out /
Report ID `4` In) and verified against live hardware telemetry and read/write
roundtrips.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import logging
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Sequence, Tuple

_logger = logging.getLogger("easysmx_d10")


# USB Identifiers
DINPUT_VID = 0x11C0
DINPUT_PID = 0x5505
XINPUT_VID = 0x045E
XINPUT_PID = 0x028E
CONFIG_USAGE_PAGE = 0xFFA0
CONFIG_USAGE = 0x0001

REPORT_ID_IN = 0x04
REPORT_ID_OUT = 0x05
REPORT_SIZE = 64

# Command IDs (byte 2 of 64-byte Report ID 5)
CMD_FACTORY_RESET = 5      # 0x05
CMD_HW_INFO = 9            # 0x09
CMD_CURVE_TABLE = 13       # 0x0D
CMD_CAPS = 48              # 0x30
CMD_STATUS = 49            # 0x31
CMD_GET_SYS_FLAG = 50      # 0x32
CMD_SET_SYS_FLAG = 51      # 0x33
CMD_SAVE_FLASH = 52        # 0x34  Commits RAM config 8744..9313 to Flash File 41
CMD_SET_RUMBLE = 53        # 0x35
CMD_SET_TURBO = 55         # 0x37
CMD_SET_TRIGGER_BOUNDS = 57  # 0x39
CMD_SET_MACRO = 58         # 0x3A
CMD_SET_REMAP = 61         # 0x3D
CMD_SET_STICK_CURVES = 62  # 0x3E
CMD_SET_STICK_ADV = 63     # 0x3F
CMD_TEST_RUMBLE = 69       # 0x45
CMD_READ_RGB = 74          # 0x4A
CMD_SET_RGB_COLOR = 75     # 0x4B
CMD_SET_RGB_MODE = 76      # 0x4C
CMD_READ_REMAPS = 80       # 0x50
CMD_SET_TRIGGER_ADV = 84   # 0x54
CMD_SET_GYRO = 91          # 0x5B
CMD_CLEAR_MACROS = 93      # 0x5D
CMD_READ_ALL_CFG = 119     # 0x77
CMD_READ_MACROS = 121      # 0x79
CMD_READ_RGB_EX = 130      # 0x82
CMD_READ_INFO_EX = 132     # 0x84
CMD_SET_TRIGGER_CURVE = 133  # 0x85
CMD_READ_FEATURES = 134    # 0x86

# Hard-blocked OTA / Bootloader signature (`buf[0]==5, buf[2]==0x53, buf[3]==0x11`)
FORBIDDEN_OTA_CMD = 0x53
FORBIDDEN_OTA_SUB = 0x11

# Explicit command whitelist derived from active D10Client read/write operations
ALLOWED_COMMANDS: frozenset[int] = frozenset(
    {
        CMD_STATUS,
        CMD_HW_INFO,
        CMD_READ_RGB,
        CMD_READ_ALL_CFG,
        CMD_READ_REMAPS,
        CMD_READ_MACROS,
        CMD_SET_RGB_COLOR,
        CMD_SET_RGB_MODE,
        CMD_SET_REMAP,
        CMD_SET_MACRO,
        CMD_SET_RUMBLE,
        CMD_SET_TURBO,
        CMD_SET_TRIGGER_BOUNDS,
        CMD_SET_TRIGGER_CURVE,
        CMD_SET_STICK_ADV,
        CMD_TEST_RUMBLE,
        CMD_SAVE_FLASH,
        CMD_FACTORY_RESET,
    }
)

# Remap slot byte order in cmd 80 readback
MULTI_NO_SUBARG_CMDS = {CMD_READ_RGB, CMD_READ_REMAPS}


class SafetyError(ValueError):
    """Raised if code attempts to build or transmit an unsafe/OTA packet."""


class ProtocolError(ValueError):
    """Raised when a device response cannot be parsed."""


@dataclass(frozen=True)
class ButtonSpec:
    code: int
    key: str
    label: str
    short: str
    category: str
    supports_turbo: bool = False
    is_back: bool = False


BUTTON_SPECS: Tuple[ButtonSpec, ...] = (
    ButtonSpec(0xA0, "A", "A (Cruz / B en Switch)", "A", "face", supports_turbo=True),
    ButtonSpec(0xA1, "B", "B (Círculo / A en Switch)", "B", "face", supports_turbo=True),
    ButtonSpec(0xA2, "X", "X (Cuadrado / Y en Switch)", "X", "face", supports_turbo=True),
    ButtonSpec(0xA3, "Y", "Y (Triángulo / X en Switch)", "Y", "face", supports_turbo=True),
    ButtonSpec(0xA4, "LB", "LB (Superior Izq.)", "LB", "shoulder", supports_turbo=True),
    ButtonSpec(0xA7, "RB", "RB (Superior Der.)", "RB", "shoulder", supports_turbo=True),
    ButtonSpec(0xA5, "LT", "LT (Gatillo Izq.)", "LT", "trigger", supports_turbo=True),
    ButtonSpec(0xA8, "RT", "RT (Gatillo Der.)", "RT", "trigger", supports_turbo=True),
    ButtonSpec(0xA6, "L3", "L3 (Clic Stick Izq.)", "L3", "stick"),
    ButtonSpec(0xA9, "R3", "R3 (Clic Stick Der.)", "R3", "stick"),
    ButtonSpec(0xAA, "SELECT", "Back / Select (-)", "-", "system"),
    ButtonSpec(0xAB, "START", "Start / Menu (+)", "+", "system"),
    ButtonSpec(0xD3, "DPAD_UP", "Cruceta Arriba", "↑", "dpad"),
    ButtonSpec(0xD4, "DPAD_DOWN", "Cruceta Abajo", "↓", "dpad"),
    ButtonSpec(0xD1, "DPAD_LEFT", "Cruceta Izquierda", "←", "dpad"),
    ButtonSpec(0xD2, "DPAD_RIGHT", "Cruceta Derecha", "→", "dpad"),
    ButtonSpec(0x01, "M1", "M1 (Trasero Der. al voltear)", "M1", "back", is_back=True),
    ButtonSpec(0x02, "M2", "M2 (Trasero Izq. al voltear)", "M2", "back", is_back=True),
)

BUTTON_BY_CODE: Dict[int, ButtonSpec] = {b.code: b for b in BUTTON_SPECS}
BUTTON_BY_KEY: Dict[str, ButtonSpec] = {b.key: b for b in BUTTON_SPECS}
STANDARD_BUTTON_SPECS: Tuple[ButtonSpec, ...] = tuple(b for b in BUTTON_SPECS if not b.is_back)
TURBO_BUTTON_CODES: Tuple[int, ...] = tuple(b.code for b in BUTTON_SPECS if b.supports_turbo)

RGB_MODES: Dict[int, str] = {
    0: "Fijo (Color sólido)",
    1: "Respiración",
    2: "Arcoíris",
    3: "Cascada",
}

MACRO_TRIGGER_MODES: Dict[int, str] = {
    1: "Al pulsar (una vez)",
    0: "Al mantener",
    2: "Bucle continuo (Toggle)",
}

TURBO_MODES: Dict[int, str] = {
    2: "Apagado",
    0: "Turbo al mantener",
    1: "Auto-Turbo",
}

RGB_PRESETS: Tuple[Tuple[str, Tuple[int, int, int]], ...] = (
    ("Azul EasySMX", (0, 115, 255)),
    ("Azul Puro", (0, 0, 255)),
    ("Cian Neón", (0, 235, 255)),
    ("Rojo Racing", (255, 20, 20)),
    ("Verde Esmeralda", (0, 235, 70)),
    ("Violeta", (175, 40, 255)),
    ("Naranja", (255, 110, 0)),
    ("Blanco Frío", (235, 245, 255)),
)


def clamp_int(value: int, lo: int, hi: int) -> int:
    return max(lo, min(hi, int(value)))


def _parse_btn_code(val: Any) -> int:
    if isinstance(val, bool):
        raise ValueError(f"Código de botón inválido: {val!r}")
    if isinstance(val, int):
        return val & 0xFF
    if isinstance(val, str):
        s = val.strip()
        if s in BUTTON_BY_KEY:
            return BUTTON_BY_KEY[s].code
        return int(s, 0) & 0xFF
    raise ValueError(f"Código de botón inválido: {val!r}")


def btn_label(code: int) -> str:
    spec = BUTTON_BY_CODE.get(code)
    return spec.label if spec else f"Botón 0x{code:02X}"


def btn_short(code: int) -> str:
    spec = BUTTON_BY_CODE.get(code)
    return spec.short if spec else f"0x{code:02X}"


def assert_packet_safe(pkt: bytes) -> None:
    """Enforce strict packet framing, OTA block, and ALLOWED_COMMANDS whitelist."""
    if len(pkt) < 4:
        raise SafetyError("Paquete demasiado corto.")
    if pkt[0] == REPORT_ID_OUT and pkt[2] == FORBIDDEN_OTA_CMD and pkt[3] == FORBIDDEN_OTA_SUB:
        raise SafetyError(
            "BLOQUEO DE SEGURIDAD: Paquete OTA/Bootloader (0x53 0x11) prohibido."
        )
    if pkt[0] != REPORT_ID_OUT:
        raise SafetyError(
            f"BLOQUEO DE SEGURIDAD: Report ID inválido (0x{pkt[0]:02X} != 0x{REPORT_ID_OUT:02X})."
        )
    if len(pkt) != REPORT_SIZE:
        raise SafetyError(
            f"BLOQUEO DE SEGURIDAD: Tamaño de frame inválido ({len(pkt)} != {REPORT_SIZE})."
        )
    frame_len = pkt[1]
    if frame_len < 3 or frame_len > REPORT_SIZE - 1:
        raise SafetyError(f"BLOQUEO DE SEGURIDAD: frame_len inválido ({frame_len}).")
    if any(b != 0 for b in pkt[frame_len + 1 :]):
        raise SafetyError(
            "BLOQUEO DE SEGURIDAD: Bytes fuera de frame_len deben estar en cero."
        )
    cmd = pkt[2]
    if cmd not in ALLOWED_COMMANDS:
        raise SafetyError(
            f"BLOQUEO DE SEGURIDAD: Comando 0x{cmd:02X} no está en la lista blanca."
        )


def build_tx_packet(cmd: int, args: Sequence[int] = (), seq: int = 1) -> bytes:
    """Build a 64-byte Report ID 5 command frame."""
    arg_list = [int(a) & 0xFF for a in args]
    frame_len = 3 + len(arg_list)  # frame_len, cmd, *args, seq
    if frame_len > REPORT_SIZE - 1:
        raise ValueError(f"Frame demasiado largo ({frame_len} > {REPORT_SIZE - 1})")
    frame = bytes([frame_len, int(cmd) & 0xFF, *arg_list, int(seq) & 0xFF])
    pkt = (bytes([REPORT_ID_OUT]) + frame).ljust(REPORT_SIZE, b"\x00")
    assert_packet_safe(pkt)
    return pkt


# ---------------- Dataclasses ----------------


@dataclass
class DeviceStatus:
    battery_pct: int = 0
    profile: int = 1
    mode_flag: int = 0
    raw_hex: str = ""


@dataclass
class DeviceInfo:
    version_bytes: Tuple[int, ...] = ()
    fw_label: str = "EasySMX D10"
    raw_hex: str = ""


@dataclass
class RgbConfig:
    enabled: bool = True
    mode: int = 2         # 0=Solid, 1=Breathing, 2=Rainbow, 3=Waterfall
    brightness: int = 100  # 0..100
    speed: int = 50        # 0..100
    r: int = 0
    g: int = 115
    b: int = 255
    has_color: bool = False


@dataclass
class MacroStep:
    buttons: List[int] = field(default_factory=lambda: [0xA0])
    hold_ms: int = 50
    wait_ms: int = 50

    def to_dict(self) -> Dict[str, Any]:
        return {
            "buttons": [BUTTON_BY_CODE[c].key if c in BUTTON_BY_CODE else c for c in self.buttons],
            "hold_ms": self.hold_ms,
            "wait_ms": self.wait_ms,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MacroStep":
        btns: List[int] = []
        for item in data.get("buttons", []):
            try:
                btns.append(_parse_btn_code(item))
            except (TypeError, ValueError):
                pass
        if not btns:
            btns = [0xA0]
        return cls(
            buttons=btns,
            hold_ms=clamp_int(data.get("hold_ms", 50), 10, 65000),
            wait_ms=clamp_int(data.get("wait_ms", 50), 10, 65000),
        )


@dataclass
class BackButtonMacro:
    button_code: int
    trigger_mode: int = 1
    steps: List[MacroStep] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return len(self.steps) > 0 and any(len(s.buttons) > 0 for s in self.steps)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "button": BUTTON_BY_CODE[self.button_code].key
            if self.button_code in BUTTON_BY_CODE
            else self.button_code,
            "trigger_mode": self.trigger_mode,
            "steps": [s.to_dict() for s in self.steps],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any], default_code: int = 0x01) -> "BackButtonMacro":
        raw_btn = data.get("button_code", data.get("button", default_code))
        try:
            code = _parse_btn_code(raw_btn)
        except (TypeError, ValueError):
            code = default_code
        return cls(
            button_code=code,
            trigger_mode=clamp_int(data.get("trigger_mode", 1), 0, 2),
            steps=[MacroStep.from_dict(s) for s in data.get("steps", [])[:16]],
        )


@dataclass
class StickConfig:
    inner_deadzone: int = 10   # 0..50
    outer_limit: int = 100     # 50..100
    invert_x: bool = False
    invert_y: bool = False
    curve_type: int = 2
    p1_x: int = 30
    p1_y: int = 30
    p2_x: int = 70
    p2_y: int = 70


@dataclass
class TriggerConfig:
    min_deadzone: int = 8     # 0..80
    max_limit: int = 95       # 20..100 (min_deadzone+5..100)
    curve_type: int = 2
    p1_x: int = 30
    p1_y: int = 30
    p2_x: int = 70
    p2_y: int = 70


@dataclass
class RumbleConfig:
    left: int = 100   # 0..100
    right: int = 100  # 0..100


@dataclass
class TurboEntry:
    button_code: int
    mode: int = 2     # 2=Off, 0=Hold, 1=Auto
    rate_hz: int = 12


@dataclass
class TelemetrySample:
    buttons_byte4: int = 0
    buttons_byte5: int = 0
    buttons_byte6: int = 0
    lx: int = 128
    ly: int = 128
    rx: int = 128
    ry: int = 128
    lt: int = 0
    rt: int = 0
    imu_raw: Tuple[int, ...] = ()


@dataclass
class ControllerProfile:
    remaps: Dict[int, int] = field(
        default_factory=lambda: {b.code: b.code for b in BUTTON_SPECS}
    )
    macros: Dict[int, BackButtonMacro] = field(
        default_factory=lambda: {
            0x01: BackButtonMacro(0x01),
            0x02: BackButtonMacro(0x02),
        }
    )
    rgb: RgbConfig = field(default_factory=RgbConfig)
    left_stick: StickConfig = field(default_factory=StickConfig)
    right_stick: StickConfig = field(default_factory=StickConfig)
    left_trigger: TriggerConfig = field(default_factory=TriggerConfig)
    right_trigger: TriggerConfig = field(default_factory=TriggerConfig)
    rumble: RumbleConfig = field(default_factory=RumbleConfig)
    turbos: Dict[int, TurboEntry] = field(
        default_factory=lambda: {
            c: TurboEntry(button_code=c, mode=2, rate_hz=12)
            for c in TURBO_BUTTON_CODES
        }
    )
    stick_swap_mode: int = 0
    gyro_raw: Tuple[int, ...] = ()

    def to_json(self) -> str:
        data = {
            "format": "easysmx_d10_profile_v1",
            "remaps": {
                (BUTTON_BY_CODE[k].key if k in BUTTON_BY_CODE else hex(k)): (
                    BUTTON_BY_CODE[v].key if v in BUTTON_BY_CODE else hex(v)
                )
                for k, v in self.remaps.items()
            },
            "macros": {
                (BUTTON_BY_CODE[k].key if k in BUTTON_BY_CODE else hex(k)): m.to_dict()
                for k, m in self.macros.items()
            },
            "rgb": asdict(self.rgb),
            "left_stick": asdict(self.left_stick),
            "right_stick": asdict(self.right_stick),
            "left_trigger": asdict(self.left_trigger),
            "right_trigger": asdict(self.right_trigger),
            "rumble": asdict(self.rumble),
            "turbos": {
                (BUTTON_BY_CODE[k].key if k in BUTTON_BY_CODE else hex(k)): {
                    "mode": t.mode,
                    "rate_hz": t.rate_hz,
                }
                for k, t in self.turbos.items()
            },
            "stick_swap_mode": int(self.stick_swap_mode),
            "gyro_raw": [int(b) for b in self.gyro_raw],
        }
        return json.dumps(data, indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, text: str) -> "ControllerProfile":
        raw = json.loads(text)
        prof = cls()
        remaps_raw = raw.get("remaps", {})
        if isinstance(remaps_raw, dict):
            ordered_remaps = sorted(
                remaps_raw.items(),
                key=lambda kv: 0 if str(kv[0]).strip() in BUTTON_BY_KEY else 1,
            )
            for k_raw, v_raw in ordered_remaps:
                k = _parse_btn_code(k_raw)
                v = _parse_btn_code(v_raw)
                prof.remaps[k] = v
        macros_raw = raw.get("macros", {})
        if isinstance(macros_raw, dict):
            ordered_macros = sorted(
                macros_raw.items(),
                key=lambda kv: 0 if str(kv[0]).strip() in BUTTON_BY_KEY else 1,
            )
            for k_raw, m_raw in ordered_macros:
                code = _parse_btn_code(k_raw)
                if code in (0x01, 0x02) and isinstance(m_raw, dict):
                    prof.macros[code] = BackButtonMacro.from_dict(m_raw, code)
        if "rgb" in raw:
            r = raw["rgb"]
            prof.rgb = RgbConfig(
                enabled=bool(r.get("enabled", True)),
                mode=clamp_int(r.get("mode", 2), 0, 3),
                brightness=clamp_int(r.get("brightness", 100), 0, 100),
                speed=clamp_int(r.get("speed", 50), 0, 100),
                r=clamp_int(r.get("r", 0), 0, 255),
                g=clamp_int(r.get("g", 115), 0, 255),
                b=clamp_int(r.get("b", 255), 0, 255),
                has_color=bool(r.get("has_color", True)),
            )
        for attr in ("left_stick", "right_stick"):
            if attr in raw:
                s = raw[attr]
                dz = clamp_int(s.get("inner_deadzone", 10), 0, 50)
                outer = clamp_int(s.get("outer_limit", 100), max(dz + 10, 50), 100)
                setattr(
                    prof,
                    attr,
                    StickConfig(
                        inner_deadzone=dz,
                        outer_limit=outer,
                        invert_x=bool(s.get("invert_x", False)),
                        invert_y=bool(s.get("invert_y", False)),
                        curve_type=clamp_int(s.get("curve_type", 2), 0, 10),
                        p1_x=clamp_int(s.get("p1_x", 30), 0, 100),
                        p1_y=clamp_int(s.get("p1_y", 30), 0, 100),
                        p2_x=clamp_int(s.get("p2_x", 70), 0, 100),
                        p2_y=clamp_int(s.get("p2_y", 70), 0, 100),
                    ),
                )
        for attr in ("left_trigger", "right_trigger"):
            if attr in raw:
                t = raw[attr]
                t_min = clamp_int(t.get("min_deadzone", 8), 0, 80)
                t_max = clamp_int(t.get("max_limit", 95), max(t_min + 5, 20), 100)
                setattr(
                    prof,
                    attr,
                    TriggerConfig(
                        min_deadzone=t_min,
                        max_limit=t_max,
                        curve_type=clamp_int(t.get("curve_type", 2), 0, 10),
                        p1_x=clamp_int(t.get("p1_x", 30), 0, 100),
                        p1_y=clamp_int(t.get("p1_y", 30), 0, 100),
                        p2_x=clamp_int(t.get("p2_x", 70), 0, 100),
                        p2_y=clamp_int(t.get("p2_y", 70), 0, 100),
                    ),
                )
        if "rumble" in raw:
            rb = raw["rumble"]
            prof.rumble = RumbleConfig(
                left=clamp_int(rb.get("left", 100), 0, 100),
                right=clamp_int(rb.get("right", 100), 0, 100),
            )
        turbos_raw = raw.get("turbos", {})
        if isinstance(turbos_raw, dict):
            ordered_turbos = sorted(
                turbos_raw.items(),
                key=lambda kv: 0 if str(kv[0]).strip() in BUTTON_BY_KEY else 1,
            )
            for k_raw, t in ordered_turbos:
                code = _parse_btn_code(k_raw)
                if code in prof.turbos and isinstance(t, dict):
                    prof.turbos[code] = TurboEntry(
                        button_code=code,
                        mode=clamp_int(t.get("mode", 2), 0, 2),
                        rate_hz=clamp_int(t.get("rate_hz", 12), 1, 50),
                    )
        if "stick_swap_mode" in raw:
            # Firmware RAM offset 8753: only 0 observed in captures; 0..1 assumed for L/R swap.
            # Write command is not implemented in D10Client until verified (read-only).
            prof.stick_swap_mode = clamp_int(raw.get("stick_swap_mode", 0), 0, 1)
        gyro_raw = raw.get("gyro_raw")
        if isinstance(gyro_raw, list):
            parsed_gyro: List[int] = []
            for item in gyro_raw[:32]:
                if isinstance(item, int) and not isinstance(item, bool):
                    parsed_gyro.append(clamp_int(item, 0, 255))
            prof.gyro_raw = tuple(parsed_gyro)
        return prof


# ---------------- Frame Encoders ----------------


def encode_rgb_color(r: int, g: int, b: int) -> Tuple[int, List[int]]:
    return CMD_SET_RGB_COLOR, [
        0x01,
        0x01,
        clamp_int(r, 0, 255),
        clamp_int(g, 0, 255),
        clamp_int(b, 0, 255),
    ]


def encode_rgb_mode(
    enabled: bool, brightness: int, speed: int, mode_idx: int
) -> Tuple[int, List[int]]:
    return CMD_SET_RGB_MODE, [
        0x01,
        1 if enabled else 0,
        clamp_int(brightness, 0, 100),
        clamp_int(speed, 0, 100),
        clamp_int(mode_idx, 0, 3),
        0x00,
    ]


def encode_remap(src_btn: int, dst_btn: int) -> Tuple[int, List[int]]:
    return CMD_SET_REMAP, [src_btn & 0xFF, dst_btn & 0xFF]


def encode_macro_clear(back_btn: int) -> Tuple[int, List[int]]:
    if back_btn not in (0x01, 0x02):
        raise ValueError("Solo M1 (0x01) o M2 (0x02) soportan macros")
    # Frame length must be >= 10 because firmware computes len_btns = r4 - 10
    return CMD_SET_MACRO, [back_btn, 0x00, 0xFF, 0x00, 0x00, 0x00, 0x00, 0x00]


def encode_macro_step(
    back_btn: int,
    trigger_mode: int,
    step_idx: int,
    step: MacroStep,
) -> Tuple[int, List[int]]:
    if back_btn not in (0x01, 0x02):
        raise ValueError("Solo M1 (0x01) o M2 (0x02) soportan macros")
    if not (0 <= step_idx <= 15):
        raise ValueError("step_idx debe estar entre 0 y 15")
    hold = clamp_int(step.hold_ms, 10, 65000)
    wait = clamp_int(step.wait_ms, 10, 65000)
    btns = [b & 0xFF for b in step.buttons if (b & 0xFF) != 0][:10]
    if not btns:
        raise ValueError("Cada paso de macro requiere al menos un botón")
    return CMD_SET_MACRO, [
        back_btn,
        clamp_int(trigger_mode, 0, 2),
        step_idx,
        (hold >> 8) & 0xFF,
        hold & 0xFF,
        (wait >> 8) & 0xFF,
        wait & 0xFF,
        *btns,
    ]


def encode_rumble(left_pct: int, right_pct: int) -> Tuple[int, List[int]]:
    return CMD_SET_RUMBLE, [clamp_int(left_pct, 0, 100), clamp_int(right_pct, 0, 100)]


def encode_rumble_test(
    left_pct: int, right_pct: int, motor_mask: int = 0x03
) -> Tuple[int, List[int]]:
    l_u8 = round(clamp_int(left_pct, 0, 100) * 255 / 100)
    r_u8 = round(clamp_int(right_pct, 0, 100) * 255 / 100)
    return CMD_TEST_RUMBLE, [l_u8, r_u8, motor_mask & 0x03]


def encode_turbo(btn_code: int, mode: int, rate_hz: int) -> Tuple[int, List[int]]:
    return CMD_SET_TURBO, [
        btn_code & 0xFF,
        clamp_int(mode, 0, 2),
        clamp_int(rate_hz, 1, 50),
    ]


def encode_stick_adv(side: int, cfg: StickConfig) -> Tuple[int, List[int]]:
    """side: 0=Left Stick, 1=Right Stick."""
    dz = clamp_int(cfg.inner_deadzone, 0, 50)
    outer = clamp_int(cfg.outer_limit, max(dz + 10, 50), 100)
    return CMD_SET_STICK_ADV, [
        clamp_int(side, 0, 1),
        dz,
        outer,
        clamp_int(cfg.p1_x, 0, 100),
        clamp_int(cfg.p2_x, 0, 100),
        1 if cfg.invert_x else 0,
        dz,
        outer,
        clamp_int(cfg.p1_y, 0, 100),
        clamp_int(cfg.p2_y, 0, 100),
        1 if cfg.invert_y else 0,
    ]


def encode_stick_basic(left: StickConfig, right: StickConfig) -> Tuple[int, List[int]]:
    """cmd 62 sets basic [min, max, inv_x, inv_y] for both sticks (NO curve points)."""
    return CMD_SET_STICK_CURVES, [
        clamp_int(left.inner_deadzone, 0, 50),
        clamp_int(left.outer_limit, max(left.inner_deadzone + 10, 50), 100),
        1 if left.invert_x else 0,
        1 if left.invert_y else 0,
        clamp_int(right.inner_deadzone, 0, 50),
        clamp_int(right.outer_limit, max(right.inner_deadzone + 10, 50), 100),
        1 if right.invert_x else 0,
        1 if right.invert_y else 0,
    ]


def encode_trigger_bounds(lt: TriggerConfig, rt: TriggerConfig) -> Tuple[int, List[int]]:
    lt_min = clamp_int(lt.min_deadzone, 0, 80)
    lt_max = clamp_int(lt.max_limit, max(lt_min + 5, 20), 100)
    rt_min = clamp_int(rt.min_deadzone, 0, 80)
    rt_max = clamp_int(rt.max_limit, max(rt_min + 5, 20), 100)
    return CMD_SET_TRIGGER_BOUNDS, [lt_min, lt_max, rt_min, rt_max]


def encode_trigger_curve(side: int, cfg: TriggerConfig) -> Tuple[int, List[int]]:
    """side: 0=LT (cmd 133 sub=3), 1=RT (cmd 133 sub=4)."""
    return CMD_SET_TRIGGER_CURVE, [
        3 if side == 0 else 4,
        0x00,
        0x00,
        clamp_int(cfg.p1_x, 0, 100),
        clamp_int(cfg.p1_y, 0, 100),
        clamp_int(cfg.p2_x, 0, 100),
        clamp_int(cfg.p2_y, 0, 100),
    ]


# ---------------- Response Decoders ----------------


def decode_status(single_resp: bytes) -> DeviceStatus:
    # Single resp starts at cmd byte (0x31): [31, p0, p1, p2, batt, flag]
    if len(single_resp) < 6 or single_resp[0] != CMD_STATUS:
        raise ProtocolError(f"Respuesta cmd49 inválida: {single_resp.hex(' ')}")
    return DeviceStatus(
        profile=single_resp[1],
        battery_pct=clamp_int(single_resp[4], 0, 100),
        mode_flag=single_resp[5],
        raw_hex=single_resp.hex(" "),
    )


def decode_info(single_resp: bytes) -> DeviceInfo:
    if len(single_resp) < 4:
        raise ProtocolError(f"Respuesta info inválida: {single_resp.hex(' ')}")
    if single_resp[0] == CMD_HW_INFO:
        ver = tuple(single_resp[1:])
        return DeviceInfo(
            version_bytes=ver,
            fw_label=f"HW/FW {single_resp[1]:02X}.{single_resp[2]:02X}.{single_resp[3]:02X}",
            raw_hex=single_resp.hex(" "),
        )
    if single_resp[0] == CMD_READ_INFO_EX:
        ver = tuple(single_resp[3:])
        return DeviceInfo(
            version_bytes=ver,
            fw_label=f"FW {single_resp[3]:02X}.{single_resp[4]:02X}.{single_resp[5]:02X}",
            raw_hex=single_resp.hex(" "),
        )
    return DeviceInfo(raw_hex=single_resp.hex(" "))


def decode_rgb(payload: bytes, fallback_color: Tuple[int, int, int] = (0, 115, 255)) -> RgbConfig:
    """Decode cmd 74 or cmd 130 payload into RgbConfig.

    Live cmd 74 tail ends at:
      0x06, on_off, bright, speed, mode_idx, 0x00, 0x00  (when mode_idx >= 2)
      0x09, on_off, bright, speed, mode_idx, 0x00, 0x01, R, G, B (when mode_idx in 0..1)
    """
    if len(payload) < 7:
        raise ProtocolError(f"Payload RGB muy corto: {payload.hex(' ')}")
    # Walk from prefix to find the trailing RGB sub-block [len, on, bright, speed, mode, 0, flag, ...]
    for pos in range(len(payload) - 6, -1, -1):
        sublen = payload[pos]
        if pos + 1 + sublen == len(payload) and sublen in (6, 9):
            block = payload[pos + 1 :]
            enabled = block[0] != 0
            brightness = clamp_int(block[1], 0, 100)
            speed = clamp_int(block[2], 0, 100)
            mode = clamp_int(block[3], 0, 3)
            has_color = len(block) >= 9 and block[5] == 1
            if has_color:
                r, g, b = block[6], block[7], block[8]
            else:
                r, g, b = fallback_color
            return RgbConfig(
                enabled=enabled,
                mode=mode,
                brightness=brightness,
                speed=speed,
                r=r,
                g=g,
                b=b,
                has_color=has_color,
            )
    raise ProtocolError(f"No se pudo ubicar bloque RGB en {payload.hex(' ')}")


def decode_remaps(payload: bytes) -> Dict[int, int]:
    """Decode cmd 80 response: `[0x36, 0x00, src, dst, ...]` (18 triplets)."""
    if len(payload) < 4:
        raise ProtocolError(f"Payload cmd80 muy corto: {payload.hex(' ')}")
    data = payload[1:]  # skip length byte (0x36 = 54)
    remaps: Dict[int, int] = {}
    for i in range(0, len(data) - 2, 3):
        src = data[i + 1]
        dst = data[i + 2]
        if src != 0:
            remaps[src] = dst
    return remaps


def decode_macros(payload: bytes) -> Dict[int, BackButtonMacro]:
    """Decode cmd 121 (arg=1) response for M1 (0x01) and M2 (0x02)."""
    res: Dict[int, BackButtonMacro] = {
        0x01: BackButtonMacro(0x01),
        0x02: BackButtonMacro(0x02),
    }
    pos = 0
    while pos + 7 <= len(payload):
        btn_code = payload[pos]
        if btn_code not in (0x01, 0x02):
            break
        trig_mode = payload[pos + 1]
        # payload[pos+2 : pos+6] = trigger_mask (4 bytes)
        step_count = payload[pos + 6]
        pos += 7
        steps: List[MacroStep] = []
        valid = True
        for _ in range(step_count):
            if pos + 6 > len(payload):
                valid = False
                break
            # hold/wait big-endian 16-bit at step[1..4], btn_count at step[5]
            hold_ms = (payload[pos + 1] << 8) | payload[pos + 2]
            wait_ms = (payload[pos + 3] << 8) | payload[pos + 4]
            n_btns = payload[pos + 5]
            pos += 6
            if pos + n_btns > len(payload):
                valid = False
                break
            btns = list(payload[pos : pos + n_btns])
            pos += n_btns
            if btns and (hold_ms > 0 or wait_ms > 0):
                steps.append(MacroStep(buttons=btns, hold_ms=hold_ms, wait_ms=wait_ms))
        if not valid:
            break
        res[btn_code] = BackButtonMacro(
            button_code=btn_code,
            trigger_mode=trig_mode if trig_mode in (0, 1, 2) else 1,
            steps=steps,
        )
    return res


def decode_all_cfg(payload: bytes, profile: Optional[ControllerProfile] = None) -> ControllerProfile:
    """Decode cmd 119 (arg=3) full configuration dump into ControllerProfile."""
    prof = profile or ControllerProfile()
    pos = 0

    def read_section() -> bytes:
        nonlocal pos
        if pos >= len(payload):
            return b""
        slen = payload[pos]
        pos += 1
        sec = payload[pos : pos + slen]
        pos += slen
        return sec

    turbo_sec = read_section()
    for i in range(0, len(turbo_sec) - 2, 3):
        code, mode, rate = turbo_sec[i], turbo_sec[i + 1], turbo_sec[i + 2]
        prof.turbos[code] = TurboEntry(button_code=code, mode=mode, rate_hz=rate)

    trig_sec = read_section()
    if len(trig_sec) >= 18:
        for side, off, attr in ((0, 0, "left_trigger"), (1, 9, "right_trigger")):
            b = trig_sec[off : off + 9]
            setattr(
                prof,
                attr,
                TriggerConfig(
                    min_deadzone=b[0],
                    max_limit=b[1],
                    curve_type=b[4],
                    p1_x=b[5],
                    p1_y=b[6],
                    p2_x=b[7],
                    p2_y=b[8],
                ),
            )

    stick_sec = read_section()
    # Layout verified from firmware & live output:
    # 0: swap_mode (8753)
    # 1..4: LX(min, max, max, inv_x), 5..8: LY(min, max, max, inv_y)
    # 9..12: RX(...), 13..16: RY(...)
    # 17..26: L_ext(10B -> tail [5..9] = curve, p1x, p1y, p2x, p2y)
    # 27..36: R_ext(10B -> tail [5..9] = curve, p1x, p1y, p2x, p2y)
    if len(stick_sec) >= 37:
        prof.stick_swap_mode = stick_sec[0]
        prof.left_stick = StickConfig(
            inner_deadzone=stick_sec[1],
            outer_limit=stick_sec[2],
            invert_x=stick_sec[4] != 0,
            invert_y=stick_sec[8] != 0,
            curve_type=stick_sec[22],
            p1_x=stick_sec[23],
            p1_y=stick_sec[24],
            p2_x=stick_sec[25],
            p2_y=stick_sec[26],
        )
        prof.right_stick = StickConfig(
            inner_deadzone=stick_sec[9],
            outer_limit=stick_sec[10],
            invert_x=stick_sec[12] != 0,
            invert_y=stick_sec[16] != 0,
            curve_type=stick_sec[32],
            p1_x=stick_sec[33],
            p1_y=stick_sec[34],
            p2_x=stick_sec[35],
            p2_y=stick_sec[36],
        )

    rumble_sec = read_section()
    if len(rumble_sec) >= 2:
        prof.rumble = RumbleConfig(left=rumble_sec[0], right=rumble_sec[1])

    gyro_sec = read_section()
    if gyro_sec:
        prof.gyro_raw = tuple(gyro_sec)

    return prof


def is_telemetry_report(report: bytes) -> bool:
    return len(report) >= 15 and report[0] == REPORT_ID_IN and report[1] == 0x1B and report[2] == 0x74


def decode_telemetry(report: bytes) -> Optional[TelemetrySample]:
    """Decode periodic 04 1b 74 06 ... telemetry packet on MI_02."""
    if not is_telemetry_report(report):
        return None
    # Layout verified on live hardware:
    # b[5..7]=buttons, b[9..12]=LX,LY,RX,RY, b[13..14]=LT,RT, b[15..26]=<6h IMU (AX,AY,AZ,GX,GY,GZ)
    import struct

    imu = ()
    if len(report) >= 27:
        imu = struct.unpack_from("<6h", report, 15)
    return TelemetrySample(
        buttons_byte4=report[5],
        buttons_byte5=report[6],
        buttons_byte6=report[7],
        lx=report[9],
        ly=report[10],
        rx=report[11],
        ry=report[12],
        lt=report[13],
        rt=report[14],
        imu_raw=imu,
    )


# ---------------- Transport & High-Level Client ----------------


class HidTransport(Protocol):
    def write_report(self, packet64: bytes) -> None: ...
    def read_report(self, timeout_ms: int = 40) -> Optional[bytes]: ...
    def drain(self) -> int: ...
    def close(self) -> None: ...


class D10Client:
    """Thread-unsafe synchronous command client (serialize calls in UI/worker lock)."""

    def __init__(self, transport: HidTransport) -> None:
        self.transport = transport
        self._seq = 1
        self.on_telemetry: Optional[Callable[[TelemetrySample], None]] = None

    def next_seq(self) -> int:
        self._seq = (self._seq % 250) + 1
        return self._seq

    def xfer(
        self,
        cmd: int,
        args: Sequence[int] = (),
        expect_multi: bool = False,
        timeout_s: float = 0.8,
        retries: int = 2,
    ) -> bytes:
        if (int(cmd) & 0xFF) == CMD_FACTORY_RESET:
            raise SafetyError(
                "BLOQUEO DE SEGURIDAD: CMD_FACTORY_RESET solo puede invocarse desde D10Client.factory_reset()."
            )
        return self._xfer(
            cmd,
            args=args,
            expect_multi=expect_multi,
            timeout_s=timeout_s,
            retries=retries,
        )

    def _xfer(
        self,
        cmd: int,
        args: Sequence[int] = (),
        expect_multi: bool = False,
        timeout_s: float = 0.8,
        retries: int = 2,
    ) -> bytes:
        import time

        last_err: Optional[Exception] = None
        for _ in range(retries):
            seq = self.next_seq()
            pkt = build_tx_packet(cmd, args, seq=seq)
            _logger.info("HID TX cmd=0x%02X len=%d seq=%d", int(cmd) & 0xFF, pkt[1], seq)
            self.transport.drain()
            self.transport.write_report(pkt)

            chunks: Dict[int, bytes] = {}
            total_chunks: Optional[int] = None
            deadline = time.monotonic() + timeout_s

            while time.monotonic() < deadline:
                rep = self.transport.read_report(timeout_ms=40)
                if not rep:
                    if expect_multi and total_chunks and len(chunks) >= total_chunks:
                        break
                    continue
                if is_telemetry_report(rep):
                    if self.on_telemetry:
                        sample = decode_telemetry(rep)
                        if sample:
                            self.on_telemetry(sample)
                    continue
                if len(rep) < 4 or rep[0] != REPORT_ID_IN:
                    continue
                plen = rep[1]
                if plen < 4 or plen >= REPORT_SIZE or rep[2] != (cmd & 0xFF):
                    continue
                if rep[plen] != seq:
                    continue

                if not expect_multi:
                    return rep[2:plen]

                if cmd in MULTI_NO_SUBARG_CMDS:
                    tot, cidx = rep[3], rep[4]
                    body = rep[5:plen]
                else:
                    tot, cidx = rep[4], rep[5]
                    body = rep[6:plen]
                total_chunks = tot
                chunks[cidx] = body
                if len(chunks) >= tot:
                    return b"".join(chunks[i] for i in range(1, tot + 1) if i in chunks)

            last_err = TimeoutError(f"Sin respuesta para comando 0x{cmd:02X}")
            _logger.warning("Timeout HID cmd=0x%02X len=%d seq=%d", int(cmd) & 0xFF, pkt[1], seq)
        assert last_err is not None
        raise last_err

    # --- Read operations ---

    def read_status(self) -> DeviceStatus:
        return decode_status(self.xfer(CMD_STATUS, [0x00], expect_multi=False))

    def read_info(self) -> DeviceInfo:
        return decode_info(self.xfer(CMD_HW_INFO, [0x00], expect_multi=False))

    def read_profile(self, fallback_color: Tuple[int, int, int] = (0, 115, 255)) -> ControllerProfile:
        prof = ControllerProfile()
        rgb_raw = self.xfer(CMD_READ_RGB, [0x00], expect_multi=True)
        prof.rgb = decode_rgb(rgb_raw, fallback_color=fallback_color)
        cfg_raw = self.xfer(CMD_READ_ALL_CFG, [0x03], expect_multi=True)
        decode_all_cfg(cfg_raw, prof)
        remap_raw = self.xfer(CMD_READ_REMAPS, [0x00], expect_multi=True)
        prof.remaps = decode_remaps(remap_raw)
        macro_raw = self.xfer(CMD_READ_MACROS, [0x01], expect_multi=True)
        prof.macros = decode_macros(macro_raw)
        return prof

    # --- Write operations (RAM-only unless save_to_flash() is called) ---

    def apply_rgb(self, cfg: RgbConfig) -> None:
        if cfg.mode in (0, 1):
            c_cmd, c_args = encode_rgb_color(cfg.r, cfg.g, cfg.b)
            self.xfer(c_cmd, c_args, expect_multi=False)
        m_cmd, m_args = encode_rgb_mode(cfg.enabled, cfg.brightness, cfg.speed, cfg.mode)
        self.xfer(m_cmd, m_args, expect_multi=False)

    def apply_remap(self, src_btn: int, dst_btn: int) -> None:
        cmd, args = encode_remap(src_btn, dst_btn)
        self.xfer(cmd, args, expect_multi=False)

    def apply_back_button(self, macro: BackButtonMacro, simple_target: int) -> None:
        """Apply either a macro/chord sequence OR a single-button remap on M1/M2."""
        if macro.active:
            c_cmd, c_args = encode_macro_clear(macro.button_code)
            self.xfer(c_cmd, c_args, expect_multi=False)
            for idx, step in enumerate(macro.steps[:16]):
                s_cmd, s_args = encode_macro_step(
                    macro.button_code, macro.trigger_mode, idx, step
                )
                self.xfer(s_cmd, s_args, expect_multi=False)
        else:
            # Ensure macro slot is cleared cleanly and apply single button remap
            c_cmd, c_args = encode_macro_clear(macro.button_code)
            self.xfer(c_cmd, c_args, expect_multi=False)
            self.apply_remap(macro.button_code, simple_target)

    def apply_all_remaps_and_macros(self, prof: ControllerProfile) -> None:
        for src, dst in prof.remaps.items():
            if src not in (0x01, 0x02):
                self.apply_remap(src, dst)
        for code in (0x01, 0x02):
            macro = prof.macros.get(code, BackButtonMacro(code))
            simple_dst = prof.remaps.get(code, code)
            self.apply_back_button(macro, simple_dst)

    def apply_sticks_and_triggers(self, prof: ControllerProfile) -> None:
        # cmd 63 sets inner_deadzone, outer_limit, P1/P2 curves, and X/Y invert together and applies.
        # Do NOT follow with cmd 62 (which writes 8757..8760 with its 4 args per stick).
        cmd_l, args_l = encode_stick_adv(0, prof.left_stick)
        self.xfer(cmd_l, args_l, expect_multi=False)
        cmd_r, args_r = encode_stick_adv(1, prof.right_stick)
        self.xfer(cmd_r, args_r, expect_multi=False)
        cmd_tb, args_tb = encode_trigger_bounds(prof.left_trigger, prof.right_trigger)
        self.xfer(cmd_tb, args_tb, expect_multi=False)
        cmd_tc0, args_tc0 = encode_trigger_curve(0, prof.left_trigger)
        self.xfer(cmd_tc0, args_tc0, expect_multi=False)
        cmd_tc1, args_tc1 = encode_trigger_curve(1, prof.right_trigger)
        self.xfer(cmd_tc1, args_tc1, expect_multi=False)

    def apply_rumble(self, rumble: RumbleConfig) -> None:
        cmd, args = encode_rumble(rumble.left, rumble.right)
        self.xfer(cmd, args, expect_multi=False)

    def test_rumble(self, left_pct: int, right_pct: int, motor_mask: int = 0x03) -> None:
        cmd, args = encode_rumble_test(left_pct, right_pct, motor_mask=motor_mask)
        self.xfer(cmd, args, expect_multi=False)

    def apply_turbos(self, turbos: Dict[int, TurboEntry]) -> None:
        for code, entry in turbos.items():
            cmd, args = encode_turbo(code, entry.mode, entry.rate_hz)
            self.xfer(cmd, args, expect_multi=False)

    def apply_full_profile_ram(self, prof: ControllerProfile) -> None:
        self.apply_all_remaps_and_macros(prof)
        self.apply_rgb(prof.rgb)
        self.apply_sticks_and_triggers(prof)
        self.apply_rumble(prof.rumble)
        self.apply_turbos(prof.turbos)

    def save_to_flash(self) -> None:
        """Apply current RAM configuration to hardware and save Flash File 41."""
        self.xfer(CMD_SAVE_FLASH, [0x00], expect_multi=False, timeout_s=1.5)

    def factory_reset(self) -> None:
        """Restore controller settings to factory defaults."""
        self._xfer(CMD_FACTORY_RESET, [0x00], expect_multi=False, timeout_s=1.5)
