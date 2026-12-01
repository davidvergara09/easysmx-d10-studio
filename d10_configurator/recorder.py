"""Calibrated telemetry-to-button mapping and live macro recorder for EasySMX D10.

Never assumes hardcoded telemetry bitmasks: every button binding MUST be learned
from explicit Phase A calibration (`calibration.json`) and tied to `(vid, pid, fw_label)`.
Never modifies protocol wire formats or auto-writes macros to hardware.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .protocol import (
    BUTTON_BY_CODE,
    BackButtonMacro,
    MacroStep,
    STANDARD_BUTTON_SPECS,
    TelemetrySample,
    btn_label,
    clamp_int,
)

MAX_RECORD_SECONDS = 30.0
MAX_MACRO_STEPS = 16
MAX_BUTTONS_PER_STEP = 10
TRIGGER_ANALOG_THRESHOLD = 128

CALIBRATION_BUTTON_ORDER: Tuple[int, ...] = tuple(b.code for b in STANDARD_BUTTON_SPECS)
DPAD_CODES: frozenset[int] = frozenset({0xD1, 0xD2, 0xD3, 0xD4})
TRIGGER_CODES: frozenset[int] = frozenset({0xA5, 0xA8})
IGNORED_BACK_CODES: frozenset[int] = frozenset({0x01, 0x02})

RECORDING_TIMING_NOTICE = (
    "La grabación depende de la tasa de muestreo de telemetría; "
    "revisa los tiempos antes de aplicar"
)


@dataclass(frozen=True)
class ButtonBinding:
    """Learned mapping from TelemetrySample bytes/axes to a single logical button."""

    kind: str  # "bit" | "hat_nibble" | "analog"
    byte_idx: int = 0  # 0=buttons_byte4, 1=buttons_byte5, 2=buttons_byte6, -1=analog
    mask: int = 0
    pressed_val: int = 0
    idle_val: int = 0
    axis: str = ""  # "lt" | "rt" when kind == "analog"
    threshold: int = TRIGGER_ANALOG_THRESHOLD

    def is_pressed(self, sample: TelemetrySample) -> bool:
        if self.kind == "analog":
            val = sample.lt if self.axis == "lt" else sample.rt
            return val > self.threshold
        raw_bytes = (
            sample.buttons_byte4 & 0xFF,
            sample.buttons_byte5 & 0xFF,
            sample.buttons_byte6 & 0xFF,
        )
        if not (0 <= self.byte_idx <= 2):
            return False
        masked = raw_bytes[self.byte_idx] & self.mask
        return masked == self.pressed_val and masked != self.idle_val

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ButtonBinding":
        return cls(
            kind=str(raw.get("kind", "bit")),
            byte_idx=int(raw.get("byte_idx", 0)),
            mask=int(raw.get("mask", 0)) & 0xFF,
            pressed_val=int(raw.get("pressed_val", 0)) & 0xFF,
            idle_val=int(raw.get("idle_val", 0)) & 0xFF,
            axis=str(raw.get("axis", "")),
            threshold=int(raw.get("threshold", TRIGGER_ANALOG_THRESHOLD)),
        )


@dataclass
class CalibrationProfile:
    vid: Optional[int]
    pid: Optional[int]
    fw_label: str
    bindings: Dict[int, ButtonBinding] = field(default_factory=dict)
    skipped_buttons: List[int] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    updated_at: str = ""

    def matches_device(
        self, vid: Optional[int], pid: Optional[int], fw_label: str
    ) -> Tuple[bool, Optional[str]]:
        if not self.bindings:
            return False, "No hay botones calibrados todavía."
        if (self.vid is not None and vid is not None and self.vid != vid) or (
            (self.vid is None) != (vid is None)
        ):
            return (
                False,
                "El VID del mando actual no coincide con la calibración guardada; vuelve a calibrar.",
            )
        if (self.pid is not None and pid is not None and self.pid != pid) or (
            (self.pid is None) != (pid is None)
        ):
            return (
                False,
                "El PID del mando actual no coincide con la calibración guardada; vuelve a calibrar.",
            )
        if (self.fw_label or "").strip() != (fw_label or "").strip():
            return (
                False,
                "La versión de firmware cambió respecto a la calibración; vuelve a calibrar.",
            )
        return True, None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "vid": self.vid,
            "pid": self.pid,
            "fw_label": self.fw_label,
            "updated_at": self.updated_at,
            "bindings": {
                (BUTTON_BY_CODE[c].key if c in BUTTON_BY_CODE else hex(c)): b.to_dict()
                for c, b in sorted(self.bindings.items())
            },
            "skipped_buttons": [
                BUTTON_BY_CODE[c].key if c in BUTTON_BY_CODE else hex(c)
                for c in self.skipped_buttons
            ],
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "CalibrationProfile":
        from .protocol import _parse_btn_code

        bindings: Dict[int, ButtonBinding] = {}
        raw_b = raw.get("bindings", {})
        if isinstance(raw_b, dict):
            for k, v in raw_b.items():
                if not isinstance(v, dict):
                    continue
                try:
                    code = _parse_btn_code(k)
                except ValueError:
                    continue
                if code in IGNORED_BACK_CODES:
                    continue
                bindings[code] = ButtonBinding.from_dict(v)

        skipped: List[int] = []
        for k in raw.get("skipped_buttons", []):
            try:
                skipped.append(_parse_btn_code(k))
            except ValueError:
                pass

        vid_raw = raw.get("vid")
        pid_raw = raw.get("pid")
        return cls(
            vid=int(vid_raw) if vid_raw is not None else None,
            pid=int(pid_raw) if pid_raw is not None else None,
            fw_label=str(raw.get("fw_label", "")),
            bindings=bindings,
            skipped_buttons=skipped,
            warnings=[str(w) for w in raw.get("warnings", [])],
            updated_at=str(raw.get("updated_at", "")),
        )


def _sample_btn_tuple(s: TelemetrySample) -> Tuple[int, int, int]:
    return (
        s.buttons_byte4 & 0xFF,
        s.buttons_byte5 & 0xFF,
        s.buttons_byte6 & 0xFF,
    )


def detect_button_binding(
    button_code: int,
    idle_samples: Sequence[TelemetrySample],
    active_samples: Sequence[TelemetrySample],
    existing_bindings: Dict[int, ButtonBinding],
) -> Tuple[Optional[ButtonBinding], Optional[str]]:
    """Infer a single button's telemetry binding from idle vs active captures.

    Rejects ambiguous captures (0 bits changed, >1 simultaneous bits outside a
    single-nibble D-pad hat, or bits already assigned to another button) so no
    unverified mapping can be written to `calibration.json`.
    """
    if button_code in IGNORED_BACK_CODES:
        return None, "M1 y M2 no pueden calibrarse para grabarse en macros."
    if not idle_samples or not active_samples:
        return None, "Faltan muestras de telemetría en reposo o pulsadas."

    # 1. Analog triggers (LT / RT threshold > 128)
    if button_code in TRIGGER_CODES:
        axis = "lt" if button_code == 0xA5 else "rt"
        other_axis = "rt" if axis == "lt" else "lt"
        idle_peak = max(getattr(s, axis) for s in idle_samples)
        active_peak = max(getattr(s, axis) for s in active_samples)
        other_active_peak = max(getattr(s, other_axis) for s in active_samples)
        if active_peak > TRIGGER_ANALOG_THRESHOLD and idle_peak <= TRIGGER_ANALOG_THRESHOLD:
            if other_active_peak > TRIGGER_ANALOG_THRESHOLD:
                return (
                    None,
                    f"Se detectaron LT y RT moviéndose a la vez; pulsa únicamente {btn_label(button_code)}.",
                )
            return (
                ButtonBinding(
                    kind="analog",
                    byte_idx=-1,
                    mask=0,
                    pressed_val=0,
                    idle_val=0,
                    axis=axis,
                    threshold=TRIGGER_ANALOG_THRESHOLD,
                ),
                None,
            )
        return (
            None,
            f"El eje analógico de {btn_label(button_code)} no superó el umbral (> {TRIGGER_ANALOG_THRESHOLD}); púlsalo a fondo.",
        )

    # 2. Digital buttons / D-pad
    idle_tuples = [_sample_btn_tuple(s) for s in idle_samples]
    rest = Counter(idle_tuples).most_common(1)[0][0]

    changed_tuples = [
        _sample_btn_tuple(s) for s in active_samples if _sample_btn_tuple(s) != rest
    ]
    if not changed_tuples:
        return (
            None,
            f"No se detectó cambio en ningún bit al pulsar {btn_label(button_code)}; mantén pulsado el botón e inténtalo de nuevo.",
        )

    # Check bitmask union across all changed samples to reject multi-button noise
    any_xor = [0, 0, 0]
    for tup in changed_tuples:
        for bi in range(3):
            any_xor[bi] |= tup[bi] ^ rest[bi]

    changed_bits: List[Tuple[int, int]] = []
    for bi in range(3):
        for bit in range(8):
            if (any_xor[bi] >> bit) & 1:
                changed_bits.append((bi, bit))

    if not changed_bits:
        return (
            None,
            f"No se detectó ningún bit válido para {btn_label(button_code)}; repite la pulsación.",
        )

    peak = Counter(changed_tuples).most_common(1)[0][0]

    if len(changed_bits) == 1:
        bi, bit = changed_bits[0]
        mask = 1 << bit
        pressed_val = peak[bi] & mask
        idle_val = rest[bi] & mask

        # If a sibling D-pad direction already registered a hat nibble on this nibble,
        # keep all directions in that nibble as consistent `hat_nibble` values.
        if button_code in DPAD_CODES:
            for other_code, ob in existing_bindings.items():
                if (
                    other_code in DPAD_CODES
                    and other_code != button_code
                    and ob.kind == "hat_nibble"
                    and ob.byte_idx == bi
                    and (ob.mask & mask) == mask
                ):
                    nib_pressed = peak[bi] & ob.mask
                    nib_idle = rest[bi] & ob.mask
                    if nib_pressed == nib_idle:
                        return (
                            None,
                            f"El patrón de cruceta para {btn_label(button_code)} coincide con el estado en reposo; repite la pulsación.",
                        )
                    for oc2, ob2 in existing_bindings.items():
                        if (
                            oc2 != button_code
                            and ob2.kind == "hat_nibble"
                            and ob2.byte_idx == bi
                            and ob2.mask == ob.mask
                            and ob2.pressed_val == nib_pressed
                        ):
                            return (
                                None,
                                f"Ese valor de cruceta ya está asignado a {btn_label(oc2)}; pulsa solo {btn_label(button_code)}.",
                            )
                    return (
                        ButtonBinding(
                            kind="hat_nibble",
                            byte_idx=bi,
                            mask=ob.mask,
                            pressed_val=nib_pressed,
                            idle_val=nib_idle,
                        ),
                        None,
                    )

        for other_code, ob in existing_bindings.items():
            if other_code == button_code:
                continue
            if ob.kind in ("bit", "hat_nibble") and ob.byte_idx == bi and (ob.mask & mask) != 0:
                return (
                    None,
                    f"Ese bit ya está asignado a {btn_label(other_code)}; repite la pulsación únicamente con {btn_label(button_code)}.",
                )

        return (
            ButtonBinding(
                kind="bit",
                byte_idx=bi,
                mask=mask,
                pressed_val=pressed_val,
                idle_val=idle_val,
            ),
            None,
        )

    # >1 bits changed: only valid for D-pad hat encoded within a single nibble of one byte
    changed_bytes = [bi for bi in range(3) if any_xor[bi] != 0]
    if button_code in DPAD_CODES and len(changed_bytes) == 1:
        bi = changed_bytes[0]
        xor_b = any_xor[bi]
        if (xor_b & 0xF0) == 0:
            nib_mask = 0x0F
        elif (xor_b & 0x0F) == 0:
            nib_mask = 0xF0
        else:
            nib_mask = 0

        if nib_mask:
            nib_pressed = peak[bi] & nib_mask
            nib_idle = rest[bi] & nib_mask
            if nib_pressed == nib_idle:
                return (
                    None,
                    f"La cruceta no mantuvo un estado estable distinto del reposo para {btn_label(button_code)}.",
                )
            for other_code, ob in existing_bindings.items():
                if other_code == button_code:
                    continue
                if ob.kind == "bit" and ob.byte_idx == bi and (ob.mask & nib_mask) != 0:
                    if other_code not in DPAD_CODES:
                        return (
                            None,
                            f"El nibble de cruceta colisiona con {btn_label(other_code)}; repite la calibración.",
                        )
                    # Upgrade previously stored single-bit D-pad sibling cleanly to hat_nibble
                    sibling_full_nib = (rest[bi] & (nib_mask ^ ob.mask)) | ob.pressed_val
                    if sibling_full_nib == nib_pressed:
                        return (
                            None,
                            f"Ese valor de cruceta colisiona con {btn_label(other_code)}; repite {btn_label(button_code)}.",
                        )
                    existing_bindings[other_code] = ButtonBinding(
                        kind="hat_nibble",
                        byte_idx=bi,
                        mask=nib_mask,
                        pressed_val=sibling_full_nib,
                        idle_val=nib_idle,
                    )
                elif (
                    ob.kind == "hat_nibble"
                    and ob.byte_idx == bi
                    and ob.mask == nib_mask
                    and ob.pressed_val == nib_pressed
                ):
                    return (
                        None,
                        f"Ese estado de cruceta ya pertenece a {btn_label(other_code)}; repite {btn_label(button_code)}.",
                    )

            return (
                ButtonBinding(
                    kind="hat_nibble",
                    byte_idx=bi,
                    mask=nib_mask,
                    pressed_val=nib_pressed,
                    idle_val=nib_idle,
                ),
                None,
            )

    return (
        None,
        f"Se detectaron múltiples bits simultáneos al pulsar {btn_label(button_code)}; pulsa únicamente ese botón e inténtalo de nuevo.",
    )


class CalibrationStore:
    """Persist button calibration alongside backups in calibration.json."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.path = self.directory / "calibration.json"

    def load(self) -> Optional[CalibrationProfile]:
        if not self.path.is_file():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            return CalibrationProfile.from_dict(raw)
        except Exception:
            return None

    def save(self, profile: CalibrationProfile) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        if not profile.updated_at:
            profile.updated_at = datetime.now().isoformat(timespec="seconds")
        self.path.write_text(
            json.dumps(profile.to_dict(), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return self.path

    def clear(self) -> None:
        try:
            if self.path.exists():
                self.path.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class ButtonPressInterval:
    """Closed press/release interval for a calibrated button."""

    button_code: int
    start_ts: float
    end_ts: float


@dataclass
class MacroRecordingResult:
    steps: List[MacroStep]
    truncated: bool = False
    warning: Optional[str] = None
    event_count: int = 0

    def to_macro(self, back_btn: int, trigger_mode: int = 1) -> BackButtonMacro:
        return BackButtonMacro(
            button_code=back_btn,
            trigger_mode=trigger_mode,
            steps=list(self.steps),
        )


def analyze_recording_quality(
    frames: Sequence[Tuple[float, TelemetrySample]],
    gap_threshold_ms: float = 20.0,
    warn_max_gap_ms: float = 30.0,
) -> Dict[str, Any]:
    """Compute effective sample rate, max inter-sample gap (ms), and >20ms gap count."""
    count = len(frames)
    if count < 2:
        return {
            "sample_count": count,
            "sample_rate_hz": 0.0,
            "max_gap_ms": 0.0,
            "gap_count": 0,
            "has_gaps": False,
            "warning": None,
        }

    timestamps = sorted(float(ts) for ts, _ in frames)
    gaps_ms = [(timestamps[i] - timestamps[i - 1]) * 1000.0 for i in range(1, count)]
    span_s = timestamps[-1] - timestamps[0]
    effective_hz = round((count - 1) / span_s, 1) if span_s > 0 else 0.0
    max_gap_ms = round(max(gaps_ms), 1)
    gap_count = sum(1 for g in gaps_ms if g > gap_threshold_ms)
    has_gaps = max_gap_ms > warn_max_gap_ms or gap_count > 0
    warning: Optional[str] = None
    if has_gaps:
        n_ms = int(round(max_gap_ms))
        warning = f"Se detectaron huecos de {n_ms} ms; los tiempos pueden ser inexactos"
    return {
        "sample_count": count,
        "sample_rate_hz": effective_hz,
        "max_gap_ms": max_gap_ms,
        "gap_count": gap_count,
        "has_gaps": has_gaps,
        "warning": warning,
    }


def active_buttons_for_sample(
    sample: TelemetrySample, calibration: CalibrationProfile
) -> Set[int]:
    """Return all currently pressed logical button codes in `calibration`."""
    pressed: Set[int] = set()
    for code, binding in calibration.bindings.items():
        if code in IGNORED_BACK_CODES:
            continue
        if binding.is_pressed(sample):
            pressed.add(code)
    return pressed


def extract_button_edges(
    frames: Sequence[Tuple[float, TelemetrySample]],
    calibration: CalibrationProfile,
) -> List[ButtonPressInterval]:
    """Detect rising/falling button edges over monotonic telemetry frames."""
    if not frames:
        return []

    intervals: List[ButtonPressInterval] = []
    held_since: Dict[int, float] = {}
    last_ts = frames[0][0]

    for ts, sample in frames:
        last_ts = ts
        current = active_buttons_for_sample(sample, calibration)
        for btn in sorted(current):
            if btn not in held_since:
                held_since[btn] = ts
        released = [btn for btn in list(held_since.keys()) if btn not in current]
        for btn in sorted(released):
            start_t = held_since.pop(btn)
            intervals.append(
                ButtonPressInterval(
                    button_code=btn,
                    start_ts=start_t,
                    end_ts=max(start_t, ts),
                )
            )

    for btn in sorted(held_since.keys()):
        start_t = held_since[btn]
        intervals.append(
            ButtonPressInterval(
                button_code=btn,
                start_ts=start_t,
                end_ts=max(start_t, last_ts),
            )
        )

    intervals.sort(key=lambda ev: (ev.start_ts, ev.end_ts, ev.button_code))
    return intervals


def _round_10ms(duration_s: float) -> int:
    ms = round(max(0.0, duration_s) * 1000.0 / 10.0) * 10
    return clamp_int(ms, 10, 65000)


def events_to_steps(events: Sequence[ButtonPressInterval]) -> MacroRecordingResult:
    """Convert button press intervals into firmware MacroStep entries (chords preserved).

    Rules:
    - Excludes M1/M2 (0x01, 0x02).
    - Overlapping presses merge into a simultaneous chord step (max 10 buttons).
    - `hold_ms` and `wait_ms` are rounded to multiples of 10 ms and clamped to 10..65000.
    - Enforces maximum 16 steps; extra steps are truncated with a warning.
    """
    filtered = sorted(
        (
            ev
            for ev in events
            if ev.button_code not in IGNORED_BACK_CODES and ev.button_code != 0
        ),
        key=lambda ev: (ev.start_ts, ev.end_ts, ev.button_code),
    )
    if not filtered:
        return MacroRecordingResult(steps=[], truncated=False, warning=None, event_count=0)

    # Group overlapping intervals into chord clusters
    clusters: List[Dict[str, Any]] = []
    for ev in filtered:
        if not clusters or ev.start_ts >= clusters[-1]["end"]:
            clusters.append(
                {
                    "start": ev.start_ts,
                    "end": max(ev.start_ts, ev.end_ts),
                    "buttons": [ev.button_code],
                }
            )
        else:
            cur = clusters[-1]
            cur["end"] = max(cur["end"], ev.end_ts)
            if (
                ev.button_code not in cur["buttons"]
                and len(cur["buttons"]) < MAX_BUTTONS_PER_STEP
            ):
                cur["buttons"].append(ev.button_code)

    truncated = len(clusters) > MAX_MACRO_STEPS
    kept = clusters[:MAX_MACRO_STEPS]

    steps: List[MacroStep] = []
    for idx, cl in enumerate(kept):
        hold_ms = _round_10ms(cl["end"] - cl["start"])
        if idx + 1 < len(kept):
            gap_s = max(0.0, kept[idx + 1]["start"] - cl["end"])
            wait_ms = _round_10ms(gap_s)
        else:
            wait_ms = 10
        steps.append(
            MacroStep(
                buttons=list(cl["buttons"][:MAX_BUTTONS_PER_STEP]),
                hold_ms=hold_ms,
                wait_ms=wait_ms,
            )
        )

    warning = None
    if truncated:
        warning = (
            f"La grabación superó el máximo de {MAX_MACRO_STEPS} pasos "
            f"({len(clusters)} detectados) y fue truncada."
        )
    return MacroRecordingResult(
        steps=steps,
        truncated=truncated,
        warning=warning,
        event_count=len(filtered),
    )
