"""Supersampled Pillow hardware artwork, live RGB renderer, and interactive D10 preview."""

from __future__ import annotations

import colorsys
import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    import tkinter as tk
except ImportError:
    tk = None  # type: ignore[assignment]

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageTk
    HAS_PILLOW = True
except ImportError:
    Image = ImageChops = ImageDraw = ImageFilter = ImageFont = ImageTk = None  # type: ignore[assignment]
    HAS_PILLOW = False

HAS_GUI_ARTWORK = tk is not None and HAS_PILLOW

from .protocol import RgbConfig, TelemetrySample, clamp_int

# Visual canvas logical size (rendered internally at 2x LANCZOS for razor-sharp edges)
PREVIEW_W = 396
PREVIEW_H = 286
SS = 2

# Colorway palette tokens shared across UI and artwork
COL_STAGE_BG = "#0B0F16"
COL_CARD_BG = "#111722"
COL_ELEVATED = "#182130"
COL_INPUT = "#0C1119"
COL_BORDER = "#222E40"
COL_TEXT = "#F1F5F9"
COL_MUTED = "#8A99AE"
COL_ACCENT = "#2563EB"
COL_CYAN = "#00D4FF"
COL_SUCCESS = "#10B981"
COL_WARNING = "#F59E0B"
COL_DANGER = "#EF4444"


def _catmull_rom_chain(
    points: Sequence[Tuple[float, float]],
    closed: bool = True,
    steps_per_seg: int = 12,
) -> List[Tuple[float, float]]:
    """Interpolate smooth organic controller curves through control vertices."""
    n = len(points)
    if n < 3:
        return list(points)
    out: List[Tuple[float, float]] = []
    limit = n if closed else n - 1
    for i in range(limit):
        p0 = points[(i - 1) % n] if closed else points[max(0, i - 1)]
        p1 = points[i % n]
        p2 = points[(i + 1) % n]
        p3 = points[(i + 2) % n] if closed else points[min(n - 1, i + 2)]
        for s in range(steps_per_seg):
            t = s / float(steps_per_seg)
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2.0 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2.0 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    if not closed:
        out.append(points[-1])
    return out


def _mirror_x(half_pts: Sequence[Tuple[float, float]], cx: float) -> List[Tuple[float, float]]:
    """Build a symmetric closed contour from right-or-left half vertices."""
    right = [(2.0 * cx - x, y) for x, y in reversed(half_pts) if abs(x - cx) > 0.25]
    return list(half_pts) + right


def _scale_pts(pts: Sequence[Tuple[float, float]], factor: float) -> List[Tuple[float, float]]:
    return [(x * factor, y * factor) for x, y in pts]


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf"] if bold else ["segoeui.ttf", "arial.ttf"]
    )
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


# Canonical hull points on 396x286 logical coordinate plane (cx = 198)
_CX = 198.0
_HULL_HALF: Tuple[Tuple[float, float], ...] = (
    (_CX, 54.0),       # top center bridge
    (152.0, 53.0),     # inner top shoulder
    (102.0, 58.0),     # outer top bumper arch
    (70.0, 82.0),      # upper handle curve
    (52.0, 128.0),     # mid outer grip
    (41.0, 186.0),     # lower grip taper
    (46.0, 224.0),     # bottom grip tip outer
    (68.0, 232.0),     # bottom grip tip center
    (93.0, 215.0),     # inner grip scoop
    (123.0, 192.0),    # upper inner horn
    (160.0, 184.0),    # center bottom chin
    (_CX, 183.0),      # center bottom bridge
)

# Translucent smoked polycarbonate grip windows (left half; mirrored for right)
_GRIP_WINDOW_LEFT: Tuple[Tuple[float, float], ...] = (
    (66.0, 146.0),
    (54.0, 186.0),
    (56.0, 218.0),
    (71.0, 224.0),
    (91.0, 208.0),
    (112.0, 184.0),
    (95.0, 154.0),
)

# EasySMX D10 characteristic angled front RGB light strips framing the translucent grips
# 7 LED nodes along each chevron channel (14 total)
_LEFT_STRIP_NODES: Tuple[Tuple[float, float], ...] = (
    (63.0, 134.0),
    (69.0, 140.0),
    (75.0, 147.0),
    (81.0, 154.0),
    (87.0, 161.0),
    (93.0, 169.0),
    (98.0, 177.0),
)
_RIGHT_STRIP_NODES: Tuple[Tuple[float, float], ...] = tuple(
    (2.0 * _CX - x, y) for x, y in _LEFT_STRIP_NODES
)

# Control coordinates (cx, cy) on front & rear views
FRONT_CONTROLS: Dict[str, Tuple[float, float, float]] = {
    # code/id -> (cx, cy, hit_radius)
    "LT": (108.0, 46.0, 18.0),
    "RT": (288.0, 46.0, 18.0),
    "LB": (105.0, 62.0, 20.0),
    "RB": (291.0, 62.0, 20.0),
    "LS": (122.0, 114.0, 24.0),
    "D_UP": (154.0, 148.0, 9.5),
    "D_DOWN": (154.0, 178.0, 9.5),
    "D_LEFT": (139.0, 163.0, 9.5),
    "D_RIGHT": (169.0, 163.0, 9.5),
    "RS": (244.0, 163.0, 24.0),
    "Y": (274.0, 93.0, 11.5),
    "B": (295.0, 114.0, 11.5),
    "A": (274.0, 135.0, 11.5),
    "X": (253.0, 114.0, 11.5),
    "Select": (171.0, 112.0, 9.5),
    "Start": (225.0, 112.0, 9.5),
    "Home": (198.0, 88.0, 12.5),
    "M_BTN": (198.0, 132.0, 8.5),
}

REAR_CONTROLS: Dict[str, Tuple[float, float, float]] = {
    "M2": (134.0, 146.0, 22.0),
    "M1": (262.0, 146.0, 22.0),
    "RT": (108.0, 48.0, 20.0),
    "LT": (288.0, 48.0, 20.0),
    "RB": (105.0, 66.0, 18.0),
    "LB": (291.0, 66.0, 18.0),
}

CONTROL_DISPLAY_NAMES: Dict[str, str] = {
    "A": "Botón A (Mecánico)",
    "B": "Botón B (Mecánico)",
    "X": "Botón X (Mecánico)",
    "Y": "Botón Y (Mecánico)",
    "LB": "Botón superior LB",
    "RB": "Botón superior RB",
    "LT": "Gatillo analógico / microswitch LT",
    "RT": "Gatillo analógico / microswitch RT",
    "LS": "Stick Izquierdo (TMR) / L3",
    "RS": "Stick Derecho (TMR) / R3",
    "D_UP": "Cruceta Arriba (EasyPos)",
    "D_DOWN": "Cruceta Abajo (EasyPos)",
    "D_LEFT": "Cruceta Izquierda (EasyPos)",
    "D_RIGHT": "Cruceta Derecha (EasyPos)",
    "Select": "Botón Select / View (-)",
    "Start": "Botón Start / Menu (+)",
    "Home": "Botón Home / Guía",
    "M_BTN": "Botón multifunción M (Hardware)",
    "M1": "Palanca trasera M1 (Derecha al voltear)",
    "M2": "Palanca trasera M2 (Izquierda al voltear)",
}


_RAINBOW_6: Tuple[Tuple[int, int, int], ...] = (
    (255, 0, 0),
    (255, 255, 0),
    (0, 255, 0),
    (0, 255, 255),
    (0, 0, 255),
    (255, 0, 255),
)

_WATERFALL_12: Tuple[Tuple[int, int, int], ...] = (
    (255, 0, 0),
    (255, 128, 0),
    (255, 255, 0),
    (128, 255, 0),
    (0, 255, 0),
    (0, 255, 128),
    (0, 255, 255),
    (0, 128, 255),
    (0, 0, 255),
    (128, 0, 255),
    (255, 0, 255),
    (255, 0, 128),
)

_WATERFALL_L_OFFSETS: Tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)
_WATERFALL_R_OFFSETS: Tuple[int, ...] = (0, 1, 2, 3, 4, 5, 6)


def rgb_cycle_seconds(mode: int, speed: int) -> float:
    """Return exact firmware full-cycle period in seconds for RGB mode and speed (0..100).

    Verified from D10 firmware (`0x06940` + `0x13a34` on 10ms tick `0x40fe2`):
      - Mode 1 (Respiración): 2 half-cycles * (2*(100 - speed) + 100) * 10ms = 6.0s .. 2.0s
      - Mode 2 (Arcoíris):    6 vertices * (2*(100 - speed) + 100) * 10ms    = 18.0s .. 6.0s
      - Mode 3 (Cascada):     12 frames * ((100 - speed) + 10) * 10ms        = 13.2s .. 1.2s
    """
    spd = clamp_int(speed, 0, 100)
    if mode == 1:
        return (2.0 * (2 * (100 - spd) + 100)) * 0.01
    if mode == 2:
        return (6.0 * (2 * (100 - spd) + 100)) * 0.01
    if mode == 3:
        return (12.0 * ((100 - spd) + 10)) * 0.01
    return 0.0


def _lerp_rgb(
    c0: Tuple[int, int, int],
    c1: Tuple[int, int, int],
    t: float,
    brightness_scale: float,
) -> Tuple[int, int, int]:
    return (
        int((c0[0] + (c1[0] - c0[0]) * t) * brightness_scale),
        int((c0[1] + (c1[1] - c0[1]) * t) * brightness_scale),
        int((c0[2] + (c1[2] - c0[2]) * t) * brightness_scale),
    )


def compute_14_led_colors(cfg: RgbConfig, phase: float) -> List[Tuple[int, int, int]]:
    """Compute exact 14-LED ARGB colors matching real EasySMX D10 firmware modes 0..3.

    Mode 0 (Fijo): uniform custom color.
    Mode 1 (Respiración): uniform linear triangle pulse (#000000 <-> color).
    Mode 2 (Arcoíris): uniform solid global color linearly interpolating across 6 hues.
    Mode 3 (Cascada): 12-frame chasing rainbow wave across L[0..6] and R[7..13].
    """
    if not cfg.enabled or cfg.brightness <= 0:
        return [(28, 36, 48)] * 14
    br = max(0.14, clamp_int(cfg.brightness, 0, 100) / 100.0)
    if cfg.mode == 0:
        c = (int(cfg.r * br), int(cfg.g * br), int(cfg.b * br))
        return [c] * 14

    u = (phase / (2.0 * math.pi)) % 1.0
    if cfg.mode == 1:
        wave = 1.0 - abs(2.0 * u - 1.0)
        k = br * wave
        return [(int(cfg.r * k), int(cfg.g * k), int(cfg.b * k))] * 14
    if cfg.mode == 2:
        pos = u * 6.0
        f0 = int(pos) % 6
        f1 = (f0 + 1) % 6
        t = pos - int(pos)
        return [_lerp_rgb(_RAINBOW_6[f0], _RAINBOW_6[f1], t, br)] * 14

    pos = u * 12.0
    f0 = int(pos) % 12
    f1 = (f0 + 1) % 12
    t = pos - int(pos)
    out: List[Tuple[int, int, int]] = []
    for idx in range(7):
        c0 = _WATERFALL_12[(f0 + _WATERFALL_L_OFFSETS[idx]) % 12]
        c1 = _WATERFALL_12[(f1 + _WATERFALL_L_OFFSETS[idx]) % 12]
        out.append(_lerp_rgb(c0, c1, t, br))
    for idx in range(7):
        c0 = _WATERFALL_12[(f0 + _WATERFALL_R_OFFSETS[idx]) % 12]
        c1 = _WATERFALL_12[(f1 + _WATERFALL_R_OFFSETS[idx]) % 12]
        out.append(_lerp_rgb(c0, c1, t, br))
    return out


class _D10ArtAssets:
    """Cached supersampled chassis layers & reusable sprite PhotoImages."""

    def __init__(self) -> None:
        self.front_base = self._render_front_base()
        self.rear_base = self._render_rear_base()
        self.stick_cap_photo = self._render_stick_cap()
        self.halo_cyan_sm = self._render_halo(26, (0, 212, 255), 185)
        self.halo_cyan_lg = self._render_halo(56, (0, 212, 255), 150)
        self.halo_emerald = self._render_halo(28, (16, 185, 129), 210)
        self.halo_rumble = self._render_halo(58, (245, 158, 11), 160)
        self.dock_base_overlay = self._render_dock_shell()

    def _stage_background(self) -> Image.Image:
        w, h = PREVIEW_W * SS, PREVIEW_H * SS
        img = Image.new("RGBA", (w, h), (11, 15, 22, 255))
        glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(glow)
        d.ellipse([w * 0.14, h * 0.08, w * 0.86, h * 0.88], fill=(24, 38, 60, 145))
        glow = glow.filter(ImageFilter.GaussianBlur(38 * SS))
        return Image.alpha_composite(img, glow)

    def _draw_drop_shadow(self, base: Image.Image) -> Image.Image:
        w, h = base.size
        sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        hull = _scale_pts(_catmull_rom_chain(_mirror_x(_HULL_HALF, _CX)), SS)
        offset_hull = [(x, y + 8 * SS) for x, y in hull]
        sd.polygon(offset_hull, fill=(0, 0, 0, 180))
        sh = sh.filter(ImageFilter.GaussianBlur(10 * SS))
        return Image.alpha_composite(base, sh)

    def _render_rumble_motor(self, draw: ImageDraw.ImageDraw, cx: float, cy: float, angle_deg: float, heavy: bool) -> None:
        # Subtle internal eccentric vibration mass inside translucent polycarbonate handles
        rad_a = math.radians(angle_deg)
        ca, sa = math.cos(rad_a), math.sin(rad_a)

        def rot(lx: float, ly: float) -> Tuple[float, float]:
            return ((cx + lx * ca - ly * sa) * SS, (cy + lx * sa + ly * ca) * SS)

        r_coil = [(rot(-7, -14)), rot(7, -14), rot(7, 4), rot(-7, 4)]
        draw.polygon(r_coil, fill=(28, 36, 48, 175), outline=(65, 82, 108, 120))
        # Semicircular steel/bronze eccentric counterweight at bottom of shaft
        weight_h = 11 if heavy else 7
        r_wt = [rot(-11, 4), rot(11, 4), rot(10, 4 + weight_h), rot(-10, 4 + weight_h)]
        draw.polygon(r_wt, fill=(84, 98, 118, 180), outline=(130, 148, 170, 130))

    def _render_front_base(self) -> Image.Image:
        img = self._stage_background()
        img = self._draw_drop_shadow(img)
        w, h = img.size
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)

        # Back LT / RT sculpted triggers peeking above bumpers
        for side in (-1, 1):
            tx = _CX + side * 90.0
            t_pts = _scale_pts(
                [
                    (tx - 24, 58),
                    (tx - 18, 37),
                    (tx + 18, 37),
                    (tx + 24, 58),
                ],
                SS,
            )
            d.polygon(t_pts, fill=(32, 41, 56, 255), outline=(74, 92, 118, 255))

        # Top bumpers LB / RB
        for bx in (106.0, 290.0):
            b_pts = _scale_pts(
                _catmull_rom_chain(
                    [
                        (bx - 32, 68),
                        (bx - 22, 50),
                        (bx + 22, 50),
                        (bx + 32, 68),
                    ],
                    closed=True,
                    steps_per_seg=8,
                ),
                SS,
            )
            d.polygon(b_pts, fill=(40, 50, 68, 255), outline=(92, 110, 136, 220))

        # Main outer hull silhouette
        hull = _scale_pts(_catmull_rom_chain(_mirror_x(_HULL_HALF, _CX)), SS)
        d.polygon(hull, fill=(24, 30, 42, 255))
        d.line(hull + [hull[0]], fill=(68, 84, 108, 230), width=int(2.2 * SS))

        # Subtle inner faceplate top sheen panel
        face_inner = _scale_pts(
            _catmull_rom_chain(
                _mirror_x(
                    (
                        (_CX, 58.0),
                        (150.0, 57.0),
                        (104.0, 62.0),
                        (76.0, 84.0),
                        (65.0, 128.0),
                        (104.0, 178.0),
                        (154.0, 179.0),
                        (_CX, 178.0),
                    ),
                    _CX,
                )
            ),
            SS,
        )
        d.polygon(face_inner, fill=(28, 36, 50, 255), outline=(48, 60, 80, 180))

        # Translucent smoked polycarbonate lower grip windows + internal motors
        left_grip = _catmull_rom_chain(_GRIP_WINDOW_LEFT, closed=True, steps_per_seg=8)
        right_grip = [(2.0 * _CX - x, y) for x, y in left_grip]
        for pts_logical, ang, heavy in ((left_grip, 16.0, True), (right_grip, -16.0, False)):
            pts_ss = _scale_pts(pts_logical, SS)
            d.polygon(pts_ss, fill=(14, 19, 28, 235), outline=(58, 72, 95, 190))

        self._render_rumble_motor(d, 76.0, 186.0, 16.0, heavy=True)
        self._render_rumble_motor(d, 320.0, 186.0, -16.0, heavy=False)

        # Subtle micro-dot grip texture inside translucent handle plates
        for gx_off, side in ((75, -1), (321, 1)):
            for row in range(6):
                for col in range(4):
                    px = (gx_off + (col - 1.5) * 6.0 + row * 1.4 * side) * SS
                    py = (162 + row * 8.5) * SS
                    d.ellipse([px - 1, py - 1, px + 1, py + 1], fill=(120, 142, 172, 42))

        # Recessed light-pipe tracks framing translucent grips
        for strip in (_LEFT_STRIP_NODES, _RIGHT_STRIP_NODES):
            pts_ss = _scale_pts(strip, SS)
            d.line(pts_ss, fill=(12, 16, 22, 255), width=int(5.5 * SS), joint="curve")

        # Analog stick gimbal wells (LS, RS)
        for sx, sy in ((122.0, 114.0), (244.0, 163.0)):
            r_well = 24.0 * SS
            d.ellipse(
                [sx * SS - r_well, sy * SS - r_well, sx * SS + r_well, sy * SS + r_well],
                fill=(13, 17, 25, 255),
                outline=(72, 88, 112, 230),
                width=int(2.0 * SS),
            )
            r_in = 19.0 * SS
            d.ellipse(
                [sx * SS - r_in, sy * SS - r_in, sx * SS + r_in, sy * SS + r_in],
                outline=(34, 46, 66, 255),
                width=int(1.2 * SS),
            )

        # EasyPos floating 8-way circular D-pad dish
        dx_c, dy_c = 154.0 * SS, 163.0 * SS
        dr = 22.0 * SS
        d.ellipse([dx_c - dr, dy_c - dr, dx_c + dr, dy_c + dr], fill=(14, 18, 26, 255), outline=(66, 80, 102, 220), width=int(1.6 * SS))
        arm_w, arm_l = 6.2 * SS, 17.5 * SS
        d.rounded_rectangle([dx_c - arm_w, dy_c - arm_l, dx_c + arm_w, dy_c + arm_l], radius=3 * SS, fill=(38, 48, 64, 255), outline=(92, 108, 134, 220))
        d.rounded_rectangle([dx_c - arm_l, dy_c - arm_w, dx_c + arm_l, dy_c + arm_w], radius=3 * SS, fill=(38, 48, 64, 255), outline=(92, 108, 134, 220))
        d.ellipse([dx_c - arm_w, dy_c - arm_w, dx_c + arm_w, dy_c + arm_w], fill=(38, 48, 64, 255))

        # ABXY mechanical face buttons
        f_btn = _load_font(10 * SS, bold=True)
        abxy = (
            ("Y", 274.0, 93.0, (251, 191, 36)),
            ("B", 295.0, 114.0, (248, 113, 113)),
            ("A", 274.0, 135.0, (52, 211, 153)),
            ("X", 253.0, 114.0, (96, 165, 250)),
        )
        for ch, bx, by, rgb in abxy:
            br = 9.5 * SS
            cx_s, cy_s = bx * SS, by * SS
            d.ellipse([cx_s - br, cy_s - br, cx_s + br, cy_s + br], fill=(18, 24, 34, 255), outline=(*rgb, 210), width=int(1.8 * SS))
            d.text((cx_s, cy_s), ch, fill=(*rgb, 245), font=f_btn, anchor="mm")

        # Center cluster: Home (non-RGB white indicator), Select (-), Start (+), M button
        f_sm = _load_font(8 * SS, bold=True)
        # Home
        hx, hy, hr = 198.0 * SS, 88.0 * SS, 10.5 * SS
        d.ellipse([hx - hr, hy - hr, hx + hr, hy + hr], fill=(20, 26, 38, 255), outline=(145, 165, 195, 210), width=int(1.5 * SS))
        d.text((hx, hy), "D", fill=(210, 224, 245, 220), font=f_sm, anchor="mm")
        # Select & Start
        for lbl, px, py in (("-", 171.0, 112.0), ("+", 225.0, 112.0)):
            cx_s, cy_s, rr = px * SS, py * SS, 7.0 * SS
            d.ellipse([cx_s - rr, cy_s - rr, cx_s + rr, cy_s + rr], fill=(24, 32, 46, 255), outline=(88, 104, 128, 220), width=int(1.4 * SS))
            d.text((cx_s, cy_s), lbl, fill=(185, 200, 220, 230), font=f_sm, anchor="mm")
        # M Button
        mx, my, mr = 198.0 * SS, 132.0 * SS, 6.2 * SS
        d.ellipse([mx - mr, my - mr, mx + mr, my + mr], fill=(22, 29, 42, 255), outline=(0, 180, 220, 160), width=int(1.2 * SS))
        d.text((mx, my), "M", fill=(160, 215, 235, 210), font=_load_font(6 * SS, bold=True), anchor="mm")

        # Etched center brand text
        d.text((_CX * SS, 156.0 * SS), "EASYSMX D10", fill=(120, 138, 164, 145), font=_load_font(7 * SS, bold=True), anchor="mm")

        comp = Image.alpha_composite(img, layer)
        return comp.resize((PREVIEW_W, PREVIEW_H), Image.Resampling.LANCZOS)

    def _render_rear_base(self) -> Image.Image:
        img = self._stage_background()
        img = self._draw_drop_shadow(img)
        w, h = img.size
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)

        # Top triggers / bumpers (Mirrored in rear view: RT/LOCK RT on left, LT/LOCK LT on right)
        f_lbl = _load_font(6.5 * SS, bold=True)
        for trig_lbl, side in (("RT", -1), ("LT", 1)):
            tx = _CX + side * 90.0
            d.polygon(
                _scale_pts([(tx - 24, 58), (tx - 18, 37), (tx + 18, 37), (tx + 24, 58)], SS),
                fill=(35, 45, 62, 255),
                outline=(82, 100, 128, 255),
            )
            d.text((tx * SS, 31.0 * SS), trig_lbl, fill=(138, 155, 178, 210), font=f_lbl, anchor="mm")
            # Trigger lock switch housing near upper palm
            lx = _CX + side * 86.0
            d.rounded_rectangle(
                [(lx - 14) * SS, 72 * SS, (lx + 14) * SS, 92 * SS],
                radius=4 * SS,
                fill=(15, 20, 30, 255),
                outline=(68, 84, 108, 220),
                width=SS,
            )
            d.rounded_rectangle(
                [(lx - 10) * SS, 76 * SS, (lx + 2) * SS, 88 * SS],
                radius=3 * SS,
                fill=(0, 190, 235, 195),
            )
            d.text((lx * SS, 98.5 * SS), f"LOCK {trig_lbl}", fill=(100, 116, 139, 210), font=f_lbl, anchor="mm")

        # Rear hull silhouette (same outer contour)
        hull = _scale_pts(_catmull_rom_chain(_mirror_x(_HULL_HALF, _CX)), SS)
        d.polygon(hull, fill=(21, 27, 38, 255))
        d.line(hull + [hull[0]], fill=(68, 84, 108, 230), width=int(2.2 * SS))

        # Sculpted ergonomic grip texture patches on rear palm handles
        for gx, side in ((75.0, -1), (321.0, 1)):
            for row in range(8):
                for col in range(5):
                    px = (gx + (col - 2.0) * 5.2 + row * 1.2 * side) * SS
                    py = (132 + row * 9.0) * SS
                    d.ellipse([px - 1, py - 1, px + 1, py + 1], fill=(110, 130, 158, 55))

        # Back center plate + X/D mode switch detail + magnetic dock pins
        d.rounded_rectangle(
            [176 * SS, 102 * SS, 220 * SS, 144 * SS],
            radius=6 * SS,
            fill=(16, 21, 30, 255),
            outline=(56, 70, 92, 210),
            width=SS,
        )
        d.text((_CX * SS, 114 * SS), "MODE", fill=(138, 155, 178, 210), font=_load_font(6 * SS, bold=True), anchor="mm")
        d.rounded_rectangle([186 * SS, 123 * SS, 210 * SS, 135 * SS], radius=4 * SS, fill=(10, 14, 22, 255), outline=(72, 88, 112, 200))
        d.rounded_rectangle([198 * SS, 125 * SS, 208 * SS, 133 * SS], radius=3 * SS, fill=(16, 185, 129, 230))
        # Pogo charging dock pins near bottom chin
        for pin_x in (184, 191, 198, 205, 212):
            d.ellipse([(pin_x - 2) * SS, 170 * SS, (pin_x + 2) * SS, 174 * SS], fill=(215, 180, 90, 210))

        # M2 (Left when flipped) & M1 (Right when flipped) curved ergonomic back paddles!
        f_pad = _load_font(9 * SS, bold=True)
        for name, side in (("M2", -1), ("M1", 1)):
            cx_p = _CX + side * 64.0
            pts_p = _scale_pts(
                [
                    (cx_p - 16 * side, 130),
                    (cx_p + 18 * side, 124),
                    (cx_p + 20 * side, 162),
                    (cx_p - 14 * side, 168),
                ],
                SS,
            )
            d.polygon(pts_p, fill=(34, 44, 62, 255), outline=(0, 212, 255, 190))
            d.line(pts_p + [pts_p[0]], fill=(0, 212, 255, 190), width=int(1.6 * SS))
            d.text((cx_p * SS, 146.0 * SS), name, fill=(235, 244, 255, 245), font=f_pad, anchor="mm")

        d.text((_CX * SS, 158.0 * SS), "EASYSMX D10 · TRASERA", fill=(120, 138, 164, 145), font=_load_font(6 * SS, bold=True), anchor="mm")

        comp = Image.alpha_composite(img, layer)
        return comp.resize((PREVIEW_W, PREVIEW_H), Image.Resampling.LANCZOS)

    def _render_dock_shell(self) -> Image.Image:
        w, h = PREVIEW_W * SS, PREVIEW_H * SS
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pts = _scale_pts([(142, 244), (254, 244), (266, 272), (130, 272)], SS)
        d.polygon(pts, fill=(22, 29, 40, 235), outline=(74, 92, 118, 220))
        d.line([(162 * SS, 250 * SS), (_CX * SS, 267 * SS), (234 * SS, 250 * SS)], fill=(15, 20, 28, 255), width=int(4.5 * SS), joint="curve")
        return img.resize((PREVIEW_W, PREVIEW_H), Image.Resampling.LANCZOS)

    def _render_stick_cap(self) -> ImageTk.PhotoImage:
        size = 38 * SS
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        c = size / 2.0
        r_out = 16.5 * SS
        d.ellipse([c - r_out, c - r_out, c + r_out, c + r_out], fill=(42, 52, 70, 255), outline=(120, 142, 174, 235), width=int(1.5 * SS))
        r_mid = 12.0 * SS
        d.ellipse([c - r_mid, c - r_mid, c + r_mid, c + r_mid], fill=(28, 36, 50, 255), outline=(66, 82, 106, 210), width=int(1.2 * SS))
        r_in = 6.0 * SS
        d.ellipse([c - r_in, c - r_in, c + r_in, c + r_in], outline=(0, 212, 255, 130), width=SS)
        img = img.resize((38, 38), Image.Resampling.LANCZOS)
        return ImageTk.PhotoImage(img)

    def _render_halo(self, px_size: int, rgb: Tuple[int, int, int], alpha: int) -> ImageTk.PhotoImage:
        img = Image.new("RGBA", (px_size, px_size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        m = px_size * 0.24
        d.ellipse([m, m, px_size - m, px_size - m], fill=(*rgb, alpha))
        img = img.filter(ImageFilter.GaussianBlur(max(2.0, px_size * 0.14)))
        d2 = ImageDraw.Draw(img)
        m2 = px_size * 0.28
        d2.ellipse([m2, m2, px_size - m2, px_size - m2], outline=(*rgb, min(255, alpha + 45)), width=2)
        return ImageTk.PhotoImage(img)


_SHARED_ASSETS: Optional[_D10ArtAssets] = None


def _get_assets() -> _D10ArtAssets:
    global _SHARED_ASSETS
    if _SHARED_ASSETS is None:
        _SHARED_ASSETS = _D10ArtAssets()
    return _SHARED_ASSETS


class D10ControllerPreview(tk.Canvas if tk is not None else object):  # type: ignore[misc]
    """Interactive supersampled EasySMX D10 controller preview (RGB + live input + M1/M2 callouts)."""

    def __init__(
        self,
        master: Any,
        on_select_control: Optional[Callable[[str], None]] = None,
        on_hover_control: Optional[Callable[[Optional[str]], None]] = None,
        **kwargs: Any,
    ) -> None:
        if tk is None or not HAS_PILLOW:
            raise RuntimeError("Se requieren Tkinter y Pillow para la vista previa gráfica.")
        super().__init__(
            master,
            width=PREVIEW_W,
            height=PREVIEW_H,
            bg=COL_STAGE_BG,
            highlightthickness=0,
            bd=0,
            **kwargs,
        )
        self._assets = _get_assets()
        self._on_select = on_select_control
        self._on_hover = on_hover_control

        self._view = "front"
        self._show_dock = False
        self._rgb_cfg = RgbConfig()
        self._rgb_phase = 0.0
        self._selected_ctrl: Optional[str] = None
        self._hovered_ctrl: Optional[str] = None
        self._m1_badge = "→ L3"
        self._m2_badge = "→ R3"

        self._bg_photo: Optional[ImageTk.PhotoImage] = None
        self._bg_item = self.create_image(0, 0, anchor=tk.NW)

        # Rumble glow halos (shown during vibration test / indicator)
        self._rumble_l_item = self.create_image(76, 186, image=self._assets.halo_rumble, state="hidden")
        self._rumble_r_item = self.create_image(320, 186, image=self._assets.halo_rumble, state="hidden")

        # Analog trigger depth bars peeking on top LT / RT shoulders
        self._lt_bar = self.create_rectangle(90, 39, 126, 43, fill="", outline="")
        self._rt_bar = self.create_rectangle(270, 39, 306, 43, fill="", outline="")

        # Movable TMR thumbstick sprites (front view only)
        self._ls_item = self.create_image(122, 114, image=self._assets.stick_cap_photo)
        self._rs_item = self.create_image(244, 163, image=self._assets.stick_cap_photo)

        # Pressed / selected button halo items keyed by control ID
        self._press_halos: Dict[str, int] = {}
        all_keys = set(FRONT_CONTROLS.keys()) | set(REAR_CONTROLS.keys())
        for cid in all_keys:
            cx, cy = FRONT_CONTROLS.get(cid, REAR_CONTROLS.get(cid, (0.0, 0.0, 10.0)))[:2]
            hid = self.create_image(cx, cy, image=self._assets.halo_cyan_sm, state="hidden")
            self._press_halos[cid] = hid

        self._sel_halo = self.create_image(-100, -100, image=self._assets.halo_emerald, state="hidden")

        # Back paddle callout tags (rear view only: M2 on Left, M1 on Right)
        self._m2_tag_bg = self.create_rectangle(22, 133, 102, 159, fill="#111A28", outline=COL_CYAN, width=1, state="hidden")
        self._m2_tag_line = self.create_line(102, 146, 117, 146, fill=COL_CYAN, width=1.5, state="hidden")
        self._m2_tag_txt = self.create_text(62, 146, text="M2 → R3", fill=COL_CYAN, font=("Segoe UI", 8, "bold"), state="hidden")
        self._m1_tag_bg = self.create_rectangle(294, 133, 374, 159, fill="#111A28", outline=COL_CYAN, width=1, state="hidden")
        self._m1_tag_line = self.create_line(279, 146, 294, 146, fill=COL_CYAN, width=1.5, state="hidden")
        self._m1_tag_txt = self.create_text(334, 146, text="M1 → L3", fill=COL_CYAN, font=("Segoe UI", 8, "bold"), state="hidden")

        # Hover info banner at top-left
        self._hover_lbl = self.create_text(
            12, 14, anchor=tk.W, text="", fill=COL_CYAN, font=("Segoe UI", 8, "bold")
        )

        self.bind("<Motion>", self._handle_motion)
        self.bind("<Leave>", self._handle_leave)
        self.bind("<Button-1>", self._handle_click)

        self._rebuild_background()
        self._sync_view_items()

    def set_view(self, view: str) -> None:
        if view in ("front", "rear") and view != self._view:
            self._view = view
            self._rebuild_background()
            self._sync_view_items()

    def set_show_dock(self, show: bool) -> None:
        if bool(show) != self._show_dock:
            self._show_dock = bool(show)
            self._rebuild_background()

    def set_back_badges(self, m1_summary: str, m2_summary: str) -> None:
        self._m1_badge = m1_summary or "Sin asignar"
        self._m2_badge = m2_summary or "Sin asignar"
        self.itemconfig(self._m1_tag_txt, text=f"M1 {self._m1_badge}")
        self.itemconfig(self._m2_tag_txt, text=f"M2 {self._m2_badge}")

    def set_selected_control(self, cid: Optional[str]) -> None:
        self._selected_ctrl = cid
        self._update_selected_halo()

    def set_rgb_config(self, cfg: RgbConfig) -> None:
        self._rgb_cfg = RgbConfig(**cfg.__dict__)
        self._rebuild_background()

    def step_rgb_animation(self) -> None:
        if self._rgb_cfg.enabled and self._rgb_cfg.mode in (1, 2, 3):
            cycle_s = rgb_cycle_seconds(self._rgb_cfg.mode, self._rgb_cfg.speed)
            self._rgb_phase = (self._rgb_phase + (2.0 * math.pi * 0.042) / cycle_s) % (2.0 * math.pi)
            self._rebuild_background()

    def flash_rumble(self, active: bool) -> None:
        st = "normal" if (active and self._view == "front") else "hidden"
        self.itemconfig(self._rumble_l_item, state=st)
        self.itemconfig(self._rumble_r_item, state=st)

    def apply_telemetry(self, s: Optional[TelemetrySample]) -> None:
        if s is None:
            self.coords(self._ls_item, 122, 114)
            self.coords(self._rs_item, 244, 163)
            self.coords(self._lt_bar, 90, 39, 90, 43)
            self.coords(self._rt_bar, 270, 39, 270, 43)
            self.itemconfig(self._lt_bar, fill="")
            self.itemconfig(self._rt_bar, fill="")
            for hid in self._press_halos.values():
                self.itemconfig(hid, state="hidden")
            return

        if self._view == "front":
            ldx = ((s.lx - 128) / 128.0) * 12.5
            ldy = ((s.ly - 128) / 128.0) * 12.5
            rdx = ((s.rx - 128) / 128.0) * 12.5
            rdy = ((s.ry - 128) / 128.0) * 12.5
            self.coords(self._ls_item, 122 + ldx, 114 + ldy)
            self.coords(self._rs_item, 244 + rdx, 163 + rdy)
            self.coords(self._press_halos["LS"], 122 + ldx, 114 + ldy)
            self.coords(self._press_halos["RS"], 244 + rdx, 163 + rdy)

        lt_w = (s.lt / 255.0) * 36.0
        rt_w = (s.rt / 255.0) * 36.0
        if self._view == "front":
            self.coords(self._lt_bar, 90, 39, 90 + lt_w, 43)
            self.coords(self._rt_bar, 306 - rt_w, 39, 306, 43)
        else:
            # Rear view mirrors left/right: RT on left, LT on right
            self.coords(self._rt_bar, 90, 39, 90 + rt_w, 43)
            self.coords(self._lt_bar, 306 - lt_w, 39, 306, 43)
        self.itemconfig(self._lt_bar, fill=COL_CYAN if s.lt > 4 else "")
        self.itemconfig(self._rt_bar, fill=COL_CYAN if s.rt > 4 else "")

        active_map = {
            "A": (s.buttons_byte4 & 0x10) != 0,
            "B": (s.buttons_byte4 & 0x20) != 0,
            "X": (s.buttons_byte4 & 0x40) != 0,
            "Y": (s.buttons_byte4 & 0x80) != 0,
            "Select": (s.buttons_byte4 & 0x04) != 0,
            "Start": (s.buttons_byte4 & 0x08) != 0,
            "LB": (s.buttons_byte5 & 0x01) != 0,
            "RB": (s.buttons_byte5 & 0x02) != 0,
            "LT": (s.buttons_byte5 & 0x04) != 0 or s.lt > 25,
            "RT": (s.buttons_byte5 & 0x08) != 0 or s.rt > 25,
            "LS": (s.buttons_byte5 & 0x10) != 0,
            "RS": (s.buttons_byte5 & 0x20) != 0,
            "D_UP": (s.buttons_byte5 & 0x40) != 0,
            "D_DOWN": (s.buttons_byte5 & 0x80) != 0,
            "D_LEFT": (s.buttons_byte6 & 0x01) != 0,
            "D_RIGHT": (s.buttons_byte6 & 0x02) != 0,
            "Home": (s.buttons_byte6 & 0x40) != 0,
        }
        visible_ctrls = FRONT_CONTROLS if self._view == "front" else REAR_CONTROLS
        for cid, hid in self._press_halos.items():
            on = active_map.get(cid, False) and (cid in visible_ctrls)
            self.itemconfig(hid, state="normal" if on else "hidden")

    def _sync_view_items(self) -> None:
        is_front = self._view == "front"
        self.itemconfig(self._ls_item, state="normal" if is_front else "hidden")
        self.itemconfig(self._rs_item, state="normal" if is_front else "hidden")
        rear_st = "hidden" if is_front else "normal"
        for itm in (self._m1_tag_bg, self._m1_tag_line, self._m1_tag_txt, self._m2_tag_bg, self._m2_tag_line, self._m2_tag_txt):
            self.itemconfig(itm, state=rear_st)
        ctrls = FRONT_CONTROLS if is_front else REAR_CONTROLS
        for cid, hid in self._press_halos.items():
            if cid in ctrls:
                cx, cy = ctrls[cid][:2]
                self.coords(hid, cx, cy)
            else:
                self.itemconfig(hid, state="hidden")
        self._update_selected_halo()

    def _update_selected_halo(self) -> None:
        ctrls = FRONT_CONTROLS if self._view == "front" else REAR_CONTROLS
        if self._selected_ctrl and self._selected_ctrl in ctrls:
            cx, cy = ctrls[self._selected_ctrl][:2]
            self.coords(self._sel_halo, cx, cy)
            self.itemconfig(self._sel_halo, state="normal")
        else:
            self.itemconfig(self._sel_halo, state="hidden")

    def _hit_test(self, x: float, y: float) -> Optional[str]:
        ctrls = FRONT_CONTROLS if self._view == "front" else REAR_CONTROLS
        best: Optional[str] = None
        best_d = 1e9
        for cid, (cx, cy, rad) in ctrls.items():
            d = math.hypot(x - cx, y - cy)
            if d <= rad and d < best_d:
                best = cid
                best_d = d
        return best

    def _handle_motion(self, ev: tk.Event) -> None:  # type: ignore[type-arg]
        cid = self._hit_test(ev.x, ev.y)
        if cid != self._hovered_ctrl:
            self._hovered_ctrl = cid
            self.configure(cursor="hand2" if cid else "")
            if cid:
                self.itemconfig(self._hover_lbl, text=CONTROL_DISPLAY_NAMES.get(cid, cid))
            else:
                self.itemconfig(self._hover_lbl, text="")
            if self._on_hover:
                self._on_hover(cid)

    def _handle_leave(self, _ev: tk.Event) -> None:  # type: ignore[type-arg]
        if self._hovered_ctrl is not None:
            self._hovered_ctrl = None
            self.configure(cursor="")
            self.itemconfig(self._hover_lbl, text="")
            if self._on_hover:
                self._on_hover(None)

    def _handle_click(self, ev: tk.Event) -> None:  # type: ignore[type-arg]
        cid = self._hit_test(ev.x, ev.y)
        if cid and self._on_select:
            self.set_selected_control(cid)
            self._on_select(cid)

    def _rebuild_background(self) -> None:
        base = (
            self._assets.front_base.copy()
            if self._view == "front"
            else self._assets.rear_base.copy()
        )
        if self._show_dock:
            base = Image.alpha_composite(base, self._assets.dock_base_overlay)

        if self._rgb_cfg.enabled and self._rgb_cfg.brightness > 0:
            leds = compute_14_led_colors(self._rgb_cfg, self._rgb_phase)
            # Half-res ambient glow pass (fast!) + crisp 1:1 LED light-pipe pass
            gw, gh = PREVIEW_W // 2, PREVIEW_H // 2
            glow_half = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
            gd = ImageDraw.Draw(glow_half)
            core = Image.new("RGBA", (PREVIEW_W, PREVIEW_H), (0, 0, 0, 0))
            cd = ImageDraw.Draw(core)

            if self._view == "front":
                # Left & right angled translucent grip light strips (7 LEDs per side = 14)
                for seg_i in range(6):
                    c = leds[seg_i]
                    p1 = _LEFT_STRIP_NODES[seg_i]
                    p2 = _LEFT_STRIP_NODES[seg_i + 1]
                    gd.line([(p1[0] * 0.5, p1[1] * 0.5), (p2[0] * 0.5, p2[1] * 0.5)], fill=(*c, 165), width=6)
                    cd.line([p1, p2], fill=(*c, 250), width=4)

                    cr = leds[7 + seg_i]
                    pr1 = _RIGHT_STRIP_NODES[seg_i]
                    pr2 = _RIGHT_STRIP_NODES[seg_i + 1]
                    gd.line([(pr1[0] * 0.5, pr1[1] * 0.5), (pr2[0] * 0.5, pr2[1] * 0.5)], fill=(*cr, 165), width=6)
                    cd.line([pr1, pr2], fill=(*cr, 250), width=4)

                # Subtle diffused light spilling inside translucent grip handles
                lc = leds[3]
                rc = leds[10]
                gd.ellipse([26, 76, 54, 108], fill=(*lc, 70))
                gd.ellipse([gw - 54, 76, gw - 26, 108], fill=(*rc, 70))
            else:
                # Rear view mirrors left/right: right grip LEDs (leds[9]) are on left edge
                lc, rc = leds[2], leds[9]
                gd.line([(32, 68), (27, 94)], fill=(*rc, 120), width=4)
                gd.line([(gw - 32, 68), (gw - 27, 94)], fill=(*lc, 120), width=4)
                cd.line([(61, 134), (52, 184)], fill=(*rc, 170), width=2)
                cd.line([(PREVIEW_W - 61, 134), (PREVIEW_W - 52, 184)], fill=(*lc, 170), width=2)

            if self._show_dock:
                dl, dc, dr = leds[1], leds[6], leds[12]
                gd.line([(81, 125), (99, 133.5)], fill=(*dl, 160), width=5)
                gd.line([(99, 133.5), (117, 125)], fill=(*dr, 160), width=5)
                cd.line([(162, 250), (_CX, 267)], fill=(*dl, 250), width=3)
                cd.line([(_CX, 267), (234, 250)], fill=(*dc, 250), width=3)

            glow_full = glow_half.filter(ImageFilter.GaussianBlur(5)).resize(
                (PREVIEW_W, PREVIEW_H), Image.Resampling.BILINEAR
            )
            base = Image.alpha_composite(base, glow_full)
            base = Image.alpha_composite(base, core)

        self._bg_photo = ImageTk.PhotoImage(base)
        self.itemconfig(self._bg_item, image=self._bg_photo)


def render_stick_curve_photo(
    width: int,
    height: int,
    inner_dz: int,
    outer_lim: int,
    p1x: int,
    p1y: int,
    p2x: int,
    p2y: int,
    title: str,
) -> ImageTk.PhotoImage:
    """Render an anti-aliased 2x Stick Range Ring + Response Curve image."""
    w2, h2 = width * SS, height * SS
    img = Image.new("RGBA", (w2, h2), (12, 17, 25, 255))
    d = ImageDraw.Draw(img)

    dz = clamp_int(inner_dz, 0, 50)
    out = clamp_int(outer_lim, max(dz + 5, 50), 100)

    # Left ring sub-panel
    r_full = min(42.0, height * 0.31) * SS
    rcx, rcy = 58 * SS, (height * 0.51) * SS
    d.ellipse([rcx - r_full, rcy - r_full, rcx + r_full, rcy + r_full], fill=(18, 24, 34, 255), outline=(52, 66, 88, 255), width=2)
    r_out = (out / 100.0) * r_full
    d.ellipse([rcx - r_out, rcy - r_out, rcx + r_out, rcy + r_out], fill=(18, 42, 74, 215), outline=(37, 99, 235, 255), width=int(2 * SS))
    r_in = (dz / 100.0) * r_full
    if r_in > 2:
        d.ellipse([rcx - r_in, rcy - r_in, rcx + r_in, rcy + r_in], fill=(58, 22, 32, 230), outline=(239, 68, 68, 240), width=int(1.6 * SS))
    d.line([rcx - r_full, rcy, rcx + r_full, rcy], fill=(42, 54, 72, 180), width=SS)
    d.line([rcx, rcy - r_full, rcx, rcy + r_full], fill=(42, 54, 72, 180), width=SS)

    f_hdr = _load_font(8 * SS, bold=True)
    f_sub = _load_font(7 * SS, bold=False)
    d.text((rcx, 11 * SS), "Rango físico", fill=(138, 153, 174, 255), font=f_hdr, anchor="mm")
    d.text((rcx, (height - 11) * SS), f"ZM {dz}% · Ext {out}%", fill=(138, 153, 174, 255), font=f_sub, anchor="mm")

    # Right response curve panel
    size = int(min(height - 34, width - 148) * SS)
    x0 = 132 * SS
    y0 = (height - 20) * SS
    d.rectangle([x0, y0 - size, x0 + size, y0], fill=(15, 21, 31, 255), outline=(52, 66, 88, 255), width=SS)
    for step in (25, 50, 75):
        gx = x0 + (step / 100.0) * size
        gy = y0 - (step / 100.0) * size
        d.line([gx, y0 - size, gx, y0], fill=(28, 36, 50, 255), width=SS)
        d.line([x0, gy, x0 + size, gy], fill=(28, 36, 50, 255), width=SS)
    # 1:1 diagonal reference
    d.line([x0, y0, x0 + size, y0 - size], fill=(56, 70, 92, 170), width=int(1.2 * SS))

    cp1x = clamp_int(p1x, 0, 100)
    cp1y = clamp_int(p1y, 0, 100)
    cp2x = max(cp1x, clamp_int(p2x, 0, 100))
    cp2y = clamp_int(p2y, 0, 100)
    pts_pct = [(0, 0), (cp1x, cp1y), (cp2x, cp2y), (100, 100)]
    pts_px = [(x0 + (px / 100.0) * size, y0 - (py / 100.0) * size) for px, py in pts_pct]

    # Subtle cyan translucent fill beneath curve
    poly_fill = pts_px + [(x0 + size, y0), (x0, y0)]
    d.polygon(poly_fill, fill=(0, 212, 255, 28))
    d.line(pts_px, fill=(0, 212, 255, 255), width=int(2.4 * SS), joint="curve")
    for px, py in pts_px[1:3]:
        pr = 4.2 * SS
        d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=(37, 99, 235, 255), outline=(241, 245, 249, 255), width=SS)

    d.text((x0 + size / 2, 11 * SS), title, fill=(138, 153, 174, 255), font=f_hdr, anchor="mm")
    d.text((x0 + size / 2, (height - 10) * SS), "Curva útil (0→100%)", fill=(138, 153, 174, 255), font=f_sub, anchor="mm")

    return ImageTk.PhotoImage(img.resize((width, height), Image.Resampling.LANCZOS))
