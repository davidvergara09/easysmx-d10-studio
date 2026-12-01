"""Post-write profile verification against wire roundtrip semantics.

Documents and accounts for fields that D10 firmware clamps, ignores, or
treats as read-only so readback checks detect real write mismatches without
reporting false positives on normal hardware behavior.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from .protocol import (
    BUTTON_BY_CODE,
    BackButtonMacro,
    ControllerProfile,
    MacroStep,
    RgbConfig,
    RumbleConfig,
    StickConfig,
    TriggerConfig,
    TurboEntry,
    clamp_int,
)

# Fields that NEVER roundtrip through `apply_full_profile_ram`:
# - `stick_swap_mode`: decoded from cmd 119 RAM offset 8753, read-only (no write cmd).
# - `gyro_raw`: decoded from cmd 119 gyro section, read-only (no write cmd).
# - `*.curve_type`: neither cmd 63 (sticks) nor cmd 57/133 (triggers) transmits curve_type.
ALWAYS_SKIPPED_FIELDS: tuple[str, ...] = (
    "stick_swap_mode",
    "gyro_raw",
    "left_stick.curve_type",
    "right_stick.curve_type",
    "left_trigger.curve_type",
    "right_trigger.curve_type",
)


@dataclass(frozen=True)
class Diff:
    section: str
    field: str
    expected: Any
    actual: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "section": self.section,
            "field": self.field,
            "expected": self.expected,
            "actual": self.actual,
        }


def _btn_name(code: int) -> str:
    spec = BUTTON_BY_CODE.get(code)
    return spec.key if spec else hex(code)


def _norm_stick(s: StickConfig) -> StickConfig:
    dz = clamp_int(s.inner_deadzone, 0, 50)
    outer = clamp_int(s.outer_limit, max(dz + 10, 50), 100)
    return StickConfig(
        inner_deadzone=dz,
        outer_limit=outer,
        invert_x=bool(s.invert_x),
        invert_y=bool(s.invert_y),
        # cmd 63 does not encode curve_type; neutralize it for comparison
        curve_type=0,
        p1_x=clamp_int(s.p1_x, 0, 100),
        p1_y=clamp_int(s.p1_y, 0, 100),
        p2_x=clamp_int(s.p2_x, 0, 100),
        p2_y=clamp_int(s.p2_y, 0, 100),
    )


def _norm_trigger(t: TriggerConfig) -> TriggerConfig:
    t_min = clamp_int(t.min_deadzone, 0, 80)
    t_max = clamp_int(t.max_limit, max(t_min + 5, 20), 100)
    return TriggerConfig(
        min_deadzone=t_min,
        max_limit=t_max,
        # cmd 57 / cmd 133 do not encode curve_type; neutralize it for comparison
        curve_type=0,
        p1_x=clamp_int(t.p1_x, 0, 100),
        p1_y=clamp_int(t.p1_y, 0, 100),
        p2_x=clamp_int(t.p2_x, 0, 100),
        p2_y=clamp_int(t.p2_y, 0, 100),
    )


def _norm_rgb(rgb: RgbConfig) -> RgbConfig:
    mode = clamp_int(rgb.mode, 0, 3)
    # Modes 2 (Rainbow) and 3 (Cascade) send only CMD_SET_RGB_MODE (`has_color=False`),
    # so decode_rgb returns a fallback color rather than stored R/G/B bytes.
    has_color = mode in (0, 1)
    return RgbConfig(
        enabled=bool(rgb.enabled),
        mode=mode,
        brightness=clamp_int(rgb.brightness, 0, 100),
        speed=clamp_int(rgb.speed, 0, 100),
        r=clamp_int(rgb.r, 0, 255) if has_color else 0,
        g=clamp_int(rgb.g, 0, 255) if has_color else 0,
        b=clamp_int(rgb.b, 0, 255) if has_color else 0,
        has_color=has_color,
    )


def _norm_macro(code: int, macro: BackButtonMacro) -> BackButtonMacro:
    steps: List[MacroStep] = []
    for raw_step in macro.steps[:16]:
        btns = [b & 0xFF for b in raw_step.buttons if (b & 0xFF) != 0][:10]
        if not btns:
            continue
        hold_ms = clamp_int(raw_step.hold_ms, 10, 65000)
        wait_ms = clamp_int(raw_step.wait_ms, 10, 65000)
        steps.append(MacroStep(buttons=btns, hold_ms=hold_ms, wait_ms=wait_ms))
    # Empty/cleared macro slots always decode with trigger_mode reset to default 1
    trig_mode = clamp_int(macro.trigger_mode, 0, 2) if steps else 1
    return BackButtonMacro(button_code=code, trigger_mode=trig_mode, steps=steps)


def normalize_for_compare(profile: ControllerProfile) -> ControllerProfile:
    """Normalize a ControllerProfile to match what firmware wires roundtrip."""
    macros: Dict[int, BackButtonMacro] = {}
    for code in (0x01, 0x02):
        src_macro = profile.macros.get(code, BackButtonMacro(button_code=code))
        macros[code] = _norm_macro(code, src_macro)

    remaps: Dict[int, int] = {}
    for src, dst in profile.remaps.items():
        s_code = src & 0xFF
        d_code = dst & 0xFF
        # When M1/M2 has an active macro, apply_back_button skips CMD_SET_REMAP for it
        if s_code in (0x01, 0x02) and macros[s_code].active:
            continue
        remaps[s_code] = d_code

    turbos: Dict[int, TurboEntry] = {}
    for code, entry in profile.turbos.items():
        c = code & 0xFF
        turbos[c] = TurboEntry(
            button_code=c,
            mode=clamp_int(entry.mode, 0, 2),
            rate_hz=clamp_int(entry.rate_hz, 1, 50),
        )

    return ControllerProfile(
        remaps=remaps,
        macros=macros,
        rgb=_norm_rgb(profile.rgb),
        left_stick=_norm_stick(profile.left_stick),
        right_stick=_norm_stick(profile.right_stick),
        left_trigger=_norm_trigger(profile.left_trigger),
        right_trigger=_norm_trigger(profile.right_trigger),
        rumble=RumbleConfig(
            left=clamp_int(profile.rumble.left, 0, 100),
            right=clamp_int(profile.rumble.right, 0, 100),
        ),
        turbos=turbos,
        stick_swap_mode=0,
        gyro_raw=(),
    )


def skipped_fields_for(expected: ControllerProfile) -> List[str]:
    """List profile fields intentionally excluded from roundtrip diffing."""
    skipped: List[str] = list(ALWAYS_SKIPPED_FIELDS)
    rgb_mode = clamp_int(expected.rgb.mode, 0, 3)
    if rgb_mode not in (0, 1):
        skipped.append(f"rgb.color (modo {rgb_mode} sin color fijo)")
    for code in (0x01, 0x02):
        macro = expected.macros.get(code)
        if macro is not None and any(
            [b & 0xFF for b in st.buttons if (b & 0xFF) != 0] for st in macro.steps[:16]
        ):
            skipped.append(f"remaps.{_btn_name(code)} (anulado por macro activo)")
    return skipped


def compare_profiles(expected: ControllerProfile, actual: ControllerProfile) -> List[Diff]:
    """Compare normalized expected vs readback profiles and return structured Diffs."""
    exp = normalize_for_compare(expected)
    act = normalize_for_compare(actual)
    diffs: List[Diff] = []

    # 1. Remaps (omit identity entries on M1/M2 if overridden by active macro)
    all_remap_keys = sorted(set(exp.remaps.keys()) | set(act.remaps.keys()))
    for src in all_remap_keys:
        if src in (0x01, 0x02) and exp.macros[src].active:
            continue
        exp_dst = exp.remaps.get(src, src)
        act_dst = act.remaps.get(src, src)
        if exp_dst != act_dst:
            diffs.append(
                Diff(
                    section="remaps",
                    field=_btn_name(src),
                    expected=_btn_name(exp_dst),
                    actual=_btn_name(act_dst),
                )
            )

    # 2. Macros (M1, M2)
    for code in (0x01, 0x02):
        em = exp.macros[code]
        am = act.macros[code]
        m_name = _btn_name(code)
        if em.trigger_mode != am.trigger_mode:
            diffs.append(
                Diff(
                    section=f"macros.{m_name}",
                    field="trigger_mode",
                    expected=em.trigger_mode,
                    actual=am.trigger_mode,
                )
            )
        if len(em.steps) != len(am.steps):
            diffs.append(
                Diff(
                    section=f"macros.{m_name}",
                    field="step_count",
                    expected=len(em.steps),
                    actual=len(am.steps),
                )
            )
            continue
        for idx, (es, as_) in enumerate(zip(em.steps, am.steps)):
            if es.buttons != as_.buttons:
                diffs.append(
                    Diff(
                        section=f"macros.{m_name}",
                        field=f"step[{idx}].buttons",
                        expected=[_btn_name(b) for b in es.buttons],
                        actual=[_btn_name(b) for b in as_.buttons],
                    )
                )
            if es.hold_ms != as_.hold_ms:
                diffs.append(
                    Diff(
                        section=f"macros.{m_name}",
                        field=f"step[{idx}].hold_ms",
                        expected=es.hold_ms,
                        actual=as_.hold_ms,
                    )
                )
            if es.wait_ms != as_.wait_ms:
                diffs.append(
                    Diff(
                        section=f"macros.{m_name}",
                        field=f"step[{idx}].wait_ms",
                        expected=es.wait_ms,
                        actual=as_.wait_ms,
                    )
                )

    # 3. RGB
    rgb_fields = ["enabled", "mode", "brightness", "speed"]
    if exp.rgb.has_color:
        rgb_fields.extend(["r", "g", "b"])
    for fname in rgb_fields:
        ev = getattr(exp.rgb, fname)
        av = getattr(act.rgb, fname)
        if ev != av:
            diffs.append(Diff(section="rgb", field=fname, expected=ev, actual=av))

    # 4. Sticks (curve_type excluded)
    stick_fields = (
        "inner_deadzone",
        "outer_limit",
        "invert_x",
        "invert_y",
        "p1_x",
        "p1_y",
        "p2_x",
        "p2_y",
    )
    for attr in ("left_stick", "right_stick"):
        es_cfg = getattr(exp, attr)
        as_cfg = getattr(act, attr)
        for fname in stick_fields:
            ev = getattr(es_cfg, fname)
            av = getattr(as_cfg, fname)
            if ev != av:
                diffs.append(Diff(section=attr, field=fname, expected=ev, actual=av))

    # 5. Triggers (curve_type excluded)
    trig_fields = ("min_deadzone", "max_limit", "p1_x", "p1_y", "p2_x", "p2_y")
    for attr in ("left_trigger", "right_trigger"):
        et_cfg = getattr(exp, attr)
        at_cfg = getattr(act, attr)
        for fname in trig_fields:
            ev = getattr(et_cfg, fname)
            av = getattr(at_cfg, fname)
            if ev != av:
                diffs.append(Diff(section=attr, field=fname, expected=ev, actual=av))

    # 6. Rumble
    for fname in ("left", "right"):
        ev = getattr(exp.rumble, fname)
        av = getattr(act.rumble, fname)
        if ev != av:
            diffs.append(Diff(section="rumble", field=fname, expected=ev, actual=av))

    # 7. Turbos
    for code in sorted(exp.turbos.keys()):
        et = exp.turbos[code]
        at = act.turbos.get(code)
        bname = _btn_name(code)
        if at is None:
            diffs.append(
                Diff(
                    section="turbos",
                    field=bname,
                    expected={"mode": et.mode, "rate_hz": et.rate_hz},
                    actual=None,
                )
            )
            continue
        if et.mode != at.mode:
            diffs.append(
                Diff(section="turbos", field=f"{bname}.mode", expected=et.mode, actual=at.mode)
            )
        if et.rate_hz != at.rate_hz:
            diffs.append(
                Diff(
                    section="turbos",
                    field=f"{bname}.rate_hz",
                    expected=et.rate_hz,
                    actual=at.rate_hz,
                )
            )

    return diffs


def build_verification_report(
    expected: ControllerProfile,
    actual: ControllerProfile | None,
    read_error: str | None = None,
) -> Dict[str, Any]:
    """Produce serialized verification metadata for StudioStateManager API responses."""
    skipped = skipped_fields_for(expected)
    if actual is None:
        return {
            "ok": None,
            "diffs": [],
            "skipped": skipped,
            "error": read_error or "No se pudo releer el perfil tras aplicar",
        }
    diffs = compare_profiles(expected, actual)
    return {
        "ok": len(diffs) == 0,
        "diffs": [d.to_dict() for d in diffs],
        "skipped": skipped,
        "error": None,
    }


@dataclass
class WritePlan:
    """Which parts of a profile must be written to bring the device RAM to `desired`."""

    full: bool = False
    remap_srcs: List[int] = field(default_factory=list)
    back_buttons: List[int] = field(default_factory=list)
    rgb: bool = False
    sticks_triggers: bool = False
    rumble: bool = False
    turbo_codes: List[int] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (
            self.full
            or self.remap_srcs
            or self.back_buttons
            or self.rgb
            or self.sticks_triggers
            or self.rumble
            or self.turbo_codes
        )

    def summary(self) -> Dict[str, Any]:
        sections: List[str] = []
        if self.full:
            sections = ["remaps", "macros", "rgb", "sticks_triggers", "rumble", "turbos"]
        else:
            if self.remap_srcs:
                sections.append("remaps")
            if self.back_buttons:
                sections.append("macros")
            if self.rgb:
                sections.append("rgb")
            if self.sticks_triggers:
                sections.append("sticks_triggers")
            if self.rumble:
                sections.append("rumble")
            if self.turbo_codes:
                sections.append("turbos")
        return {
            "full": self.full,
            "sections": sections,
            "changed_count": (
                len(self.remap_srcs)
                + len(self.back_buttons)
                + int(self.rgb)
                + int(self.sticks_triggers)
                + int(self.rumble)
                + len(self.turbo_codes)
            ),
        }


def plan_profile_writes(
    desired: ControllerProfile, current: ControllerProfile | None
) -> WritePlan:
    """Diff `desired` against the profile read back from the device.

    Uses the same normalization as RAM verification, so a section is skipped only when
    writing it would encode exactly what the device already reports. Without a readable
    current profile everything is written.
    """
    if current is None:
        return WritePlan(full=True)
    exp = normalize_for_compare(desired)
    act = normalize_for_compare(current)
    plan = WritePlan()

    for src in sorted(exp.remaps):
        if src in (0x01, 0x02):
            continue
        if exp.remaps[src] != act.remaps.get(src, src):
            plan.remap_srcs.append(src)

    for code in (0x01, 0x02):
        macro_changed = exp.macros[code] != act.macros[code]
        remap_changed = (
            not exp.macros[code].active
            and exp.remaps.get(code, code) != act.remaps.get(code, code)
        )
        if macro_changed or remap_changed:
            plan.back_buttons.append(code)

    plan.rgb = exp.rgb != act.rgb
    plan.sticks_triggers = (
        exp.left_stick != act.left_stick
        or exp.right_stick != act.right_stick
        or exp.left_trigger != act.left_trigger
        or exp.right_trigger != act.right_trigger
    )
    plan.rumble = exp.rumble != act.rumble
    plan.turbo_codes = [
        code for code in sorted(exp.turbos) if exp.turbos[code] != act.turbos.get(code)
    ]
    return plan
