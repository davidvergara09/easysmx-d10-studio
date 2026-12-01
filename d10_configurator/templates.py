"""Built-in starting profiles shown to new users (they become normal, editable profiles)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List

from .protocol import ControllerProfile, RgbConfig, StickConfig, TriggerConfig, RumbleConfig

# Emoji icons a profile can use (kept small and fixed so files stay portable).
PROFILE_ICONS = ("🎮", "🎯", "🏎️", "🕹️", "⚔️", "⚽", "⭐", "🌙")
DEFAULT_ICON = "🎮"


@dataclass(frozen=True)
class ProfileTemplate:
    key: str
    name: str          # Spanish source name (the UI translates it)
    icon: str
    description: str   # Spanish source text (the UI translates it)
    build: Callable[[], ControllerProfile]


def _sticks(prof: ControllerProfile, dz: int, p1: tuple, p2: tuple) -> None:
    for attr in ("left_stick", "right_stick"):
        setattr(
            prof,
            attr,
            StickConfig(inner_deadzone=dz, outer_limit=100, p1_x=p1[0], p1_y=p1[1], p2_x=p2[0], p2_y=p2[1]),
        )


def _triggers(prof: ControllerProfile, lo: int, hi: int) -> None:
    for attr in ("left_trigger", "right_trigger"):
        setattr(prof, attr, TriggerConfig(min_deadzone=lo, max_limit=hi))


def _normal() -> ControllerProfile:
    return ControllerProfile()


def _fps() -> ControllerProfile:
    prof = ControllerProfile()
    _sticks(prof, 6, (35, 20), (75, 58))
    _triggers(prof, 2, 35)
    prof.rumble = RumbleConfig(left=40, right=40)
    prof.remaps[0x01] = 0xA0  # M1 -> A (jump)
    prof.remaps[0x02] = 0xA1  # M2 -> B (crouch)
    prof.rgb = RgbConfig(enabled=True, mode=0, brightness=80, speed=50, r=255, g=20, b=20, has_color=True)
    return prof


def _racing() -> ControllerProfile:
    prof = ControllerProfile()
    _sticks(prof, 3, (30, 30), (70, 70))
    _triggers(prof, 0, 100)
    prof.rumble = RumbleConfig(left=100, right=100)
    prof.rgb = RgbConfig(enabled=True, mode=0, brightness=80, speed=50, r=255, g=110, b=0, has_color=True)
    return prof


def _platform() -> ControllerProfile:
    prof = ControllerProfile()
    _sticks(prof, 5, (22, 34), (60, 78))
    prof.rumble = RumbleConfig(left=70, right=70)
    prof.rgb = RgbConfig(enabled=True, mode=0, brightness=80, speed=50, r=0, g=235, b=70, has_color=True)
    return prof


TEMPLATES: List[ProfileTemplate] = [
    ProfileTemplate("normal", "Normal", "🎮", "Ajustes de fábrica, para cualquier juego.", _normal),
    ProfileTemplate(
        "fps",
        "FPS competitivo",
        "🎯",
        "Gatillos de recorrido corto, sticks precisos y palancas traseras para saltar (A) y agacharse (B). Luz roja.",
        _fps,
    ),
    ProfileTemplate(
        "racing",
        "Carreras",
        "🏎️",
        "Gatillos con recorrido completo para acelerar y frenar con precisión, dirección lineal. Luz naranja.",
        _racing,
    ),
    ProfileTemplate(
        "platform",
        "Plataformas",
        "🕹️",
        "Respuesta ágil de los sticks y vibración moderada. Luz verde.",
        _platform,
    ),
]

TEMPLATES_BY_KEY: Dict[str, ProfileTemplate] = {t.key: t for t in TEMPLATES}
