"""Modern dark-theme tactile UI components for EasySMX D10 Studio."""

from __future__ import annotations

import tkinter as tk
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .artwork import (
    COL_ACCENT,
    COL_BORDER,
    COL_CARD_BG,
    COL_CYAN,
    COL_ELEVATED,
    COL_INPUT,
    COL_MUTED,
    COL_STAGE_BG,
    COL_TEXT,
    render_stick_curve_photo,
)
from .protocol import clamp_int


class ModernSlider(tk.Frame):
    """Sleek pill-track slider with glowing circular thumb and numeric pill readout."""

    def __init__(
        self,
        master: tk.Widget,
        label: str,
        variable: tk.IntVar,
        from_: int,
        to: int,
        command: Optional[Callable[[], None]] = None,
        label_width: int = 18,
        suffix: str = "%",
        bg: str = COL_CARD_BG,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, bg=bg, **kwargs)
        self.variable = variable
        self.lo = from_
        self.hi = to
        self.command = command
        self._suffix = suffix
        self._bg = bg
        self._hover = False
        self._dragging = False

        tk.Label(
            self,
            text=label,
            bg=bg,
            fg=COL_MUTED,
            width=label_width,
            anchor=tk.W,
            font=("Segoe UI", 9),
        ).pack(side=tk.LEFT)

        self._val_lbl = tk.Label(
            self,
            text=f"{variable.get()}{suffix}",
            bg=COL_ELEVATED,
            fg=COL_CYAN,
            width=5,
            pady=2,
            font=("Consolas", 9, "bold"),
        )
        self._val_lbl.pack(side=tk.RIGHT, padx=(8, 0))

        self._canvas = tk.Canvas(
            self,
            height=22,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self._canvas.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._track_bg = self._canvas.create_line(8, 11, 120, 11, fill="#1E293B", width=6, capstyle=tk.ROUND)
        self._track_fill = self._canvas.create_line(8, 11, 60, 11, fill=COL_CYAN, width=6, capstyle=tk.ROUND)
        self._knob_halo = self._canvas.create_oval(0, 0, 0, 0, fill="#174666", outline="", state="hidden")
        self._knob = self._canvas.create_oval(0, 0, 12, 12, fill="#F8FAFC", outline=COL_CYAN, width=2)

        self._canvas.bind("<Configure>", lambda _e: self._redraw())
        self._canvas.bind("<Button-1>", self._on_press)
        self._canvas.bind("<B1-Motion>", self._on_drag)
        self._canvas.bind("<ButtonRelease-1>", self._on_release)
        self._canvas.bind("<Enter>", lambda _e: self._set_hover(True))
        self._canvas.bind("<Leave>", lambda _e: self._set_hover(False))

        self._trace_id = self.variable.trace_add("write", lambda *_a: self._sync_from_var())
        self.bind("<Destroy>", self._on_destroy)
        self._redraw()

    def _on_destroy(self, ev: tk.Event) -> None:  # type: ignore[type-arg]
        if ev.widget is self:
            try:
                self.variable.trace_remove("write", self._trace_id)
            except Exception:
                pass

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        self._redraw()

    def _x_to_val(self, x: float) -> int:
        w = max(40, self._canvas.winfo_width())
        pad = 9.0
        span = max(1.0, w - 2.0 * pad)
        frac = min(1.0, max(0.0, (x - pad) / span))
        return int(round(self.lo + frac * (self.hi - self.lo)))

    def _on_press(self, ev: tk.Event) -> None:  # type: ignore[type-arg]
        self._dragging = True
        self._apply_x(ev.x)

    def _on_drag(self, ev: tk.Event) -> None:  # type: ignore[type-arg]
        if self._dragging:
            self._apply_x(ev.x)

    def _on_release(self, _ev: tk.Event) -> None:  # type: ignore[type-arg]
        self._dragging = False
        self._redraw()

    def _apply_x(self, x: float) -> None:
        val = clamp_int(self._x_to_val(x), self.lo, self.hi)
        if val != self.variable.get():
            self.variable.set(val)
            if self.command:
                self.command()

    def _sync_from_var(self) -> None:
        try:
            v = clamp_int(int(self.variable.get()), self.lo, self.hi)
        except Exception:
            v = self.lo
        self._val_lbl.config(text=f"{v}{self._suffix}")
        self._redraw()

    def _redraw(self) -> None:
        w = max(40, self._canvas.winfo_width())
        pad = 9.0
        cy = 11.0
        span = max(1.0, w - 2.0 * pad)
        try:
            v = clamp_int(int(self.variable.get()), self.lo, self.hi)
        except Exception:
            v = self.lo
        frac = (v - self.lo) / float(max(1, self.hi - self.lo))
        kx = pad + frac * span

        self._canvas.coords(self._track_bg, pad, cy, w - pad, cy)
        self._canvas.coords(self._track_fill, pad, cy, max(pad + 0.5, kx), cy)
        kr = 6.5 if (self._hover or self._dragging) else 5.5
        self._canvas.coords(self._knob, kx - kr, cy - kr, kx + kr, cy + kr)
        if self._hover or self._dragging:
            hr = 10.0
            self._canvas.coords(self._knob_halo, kx - hr, cy - hr, kx + hr, cy + hr)
            self._canvas.itemconfig(self._knob_halo, state="normal")
        else:
            self._canvas.itemconfig(self._knob_halo, state="hidden")


class ModernToggle(tk.Frame):
    """Tactile animated capsule switch paired with clean text label."""

    def __init__(
        self,
        master: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        command: Optional[Callable[[], None]] = None,
        bg: str = COL_CARD_BG,
        font_size: int = 9,
        **kwargs: Any,
    ) -> None:
        super().__init__(master, bg=bg, cursor="hand2", **kwargs)
        self.variable = variable
        self.command = command
        self._bg = bg

        self._sw = tk.Canvas(self, width=38, height=20, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._sw.pack(side=tk.LEFT, padx=(0, 8))

        self._lbl = tk.Label(self, text=text, bg=bg, fg=COL_TEXT, font=("Segoe UI", font_size), cursor="hand2")
        self._lbl.pack(side=tk.LEFT)

        self._pill = self._sw.create_line(10, 10, 28, 10, width=16, capstyle=tk.ROUND, fill="#243044")
        self._knob = self._sw.create_oval(4, 4, 16, 16, fill="#CBD5E1", outline="")

        for widget in (self, self._sw, self._lbl):
            widget.bind("<Button-1>", self._toggle)

        self._trace_id = self.variable.trace_add("write", lambda *_a: self._redraw())
        self.bind("<Destroy>", self._on_destroy)
        self._redraw()

    def _on_destroy(self, ev: tk.Event) -> None:  # type: ignore[type-arg]
        if ev.widget is self:
            try:
                self.variable.trace_remove("write", self._trace_id)
            except Exception:
                pass

    def _toggle(self, _ev: Optional[tk.Event] = None) -> None:  # type: ignore[type-arg]
        self.variable.set(not bool(self.variable.get()))
        if self.command:
            self.command()

    def _redraw(self) -> None:
        on = bool(self.variable.get())
        self._sw.itemconfig(self._pill, fill=COL_ACCENT if on else "#243044")
        if on:
            self._sw.coords(self._knob, 22, 4, 34, 16)
            self._sw.itemconfig(self._knob, fill="#FFFFFF")
            self._lbl.config(fg=COL_TEXT)
        else:
            self._sw.coords(self._knob, 4, 4, 16, 16)
            self._sw.itemconfig(self._knob, fill="#94A3B8")
            self._lbl.config(fg=COL_MUTED)


class SegmentedPills(tk.Frame):
    """Compact pill-tab selector bar for navigation tabs, Front/Rear, and Back-button modes."""

    def __init__(
        self,
        master: tk.Widget,
        items: Sequence[Tuple[str, str]],
        initial: Optional[str] = None,
        on_select: Optional[Callable[[str], None]] = None,
        bg: str = COL_STAGE_BG,
        padx_btn: int = 12,
        pady_btn: int = 5,
        font_size: int = 9,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            master,
            bg=COL_INPUT,
            highlightbackground=COL_BORDER,
            highlightthickness=1,
            padx=3,
            pady=3,
            **kwargs,
        )
        self._on_select = on_select
        self._buttons: Dict[str, tk.Label] = {}  # type: ignore[name-defined]
        self.current = initial or (items[0][0] if items else "")

        for key, title in items:
            lbl = tk.Label(
                self,
                text=title,
                bg=COL_INPUT,
                fg=COL_MUTED,
                padx=padx_btn,
                pady=pady_btn,
                font=("Segoe UI", font_size, "bold"),
                cursor="hand2",
            )
            lbl.pack(side=tk.LEFT, padx=1)
            lbl.bind("<Button-1>", lambda _e, k=key: self.select(k, notify=True))
            lbl.bind("<Enter>", lambda _e, k=key: self._on_hover(k, True))
            lbl.bind("<Leave>", lambda _e, k=key: self._on_hover(k, False))
            self._buttons[key] = lbl

        self._refresh()

    def _on_hover(self, key: str, entering: bool) -> None:
        if key == self.current:
            return
        self._buttons[key].config(fg=COL_TEXT if entering else COL_MUTED, bg="#162030" if entering else COL_INPUT)

    def select(self, key: str, notify: bool = False) -> None:
        if key not in self._buttons:
            return
        changed = key != self.current
        self.current = key
        self._refresh()
        if notify and changed and self._on_select:
            self._on_select(key)

    def _refresh(self) -> None:
        for k, lbl in self._buttons.items():
            if k == self.current:
                lbl.config(bg=COL_ACCENT, fg="#FFFFFF")
            else:
                lbl.config(bg=COL_INPUT, fg=COL_MUTED)


class StickCurveCanvas(tk.Label):
    """Anti-aliased supersampled Stick Range Ring + Response Curve widget."""

    def __init__(self, master: tk.Widget, title: str, width: int = 336, height: int = 132, **kwargs: Any) -> None:
        super().__init__(
            master,
            bg=COL_INPUT,
            highlightthickness=1,
            highlightbackground=COL_BORDER,
            bd=0,
            **kwargs,
        )
        self._title = title
        self._img_w = width
        self._img_h = height
        self._photo = None
        self.render_curve(10, 100, 30, 30, 70, 70)

    def render_curve(self, inner_dz: int, outer_lim: int, p1x: int, p1y: int, p2x: int, p2y: int) -> None:
        self._photo = render_stick_curve_photo(
            self._img_w, self._img_h, inner_dz, outer_lim, p1x, p1y, p2x, p2y, self._title
        )
        self.config(image=self._photo)


class ImuVisualizer(tk.Canvas):
    """Compact 6-axis IMU live bar visualizer (Accel XYZ + Gyro XYZ)."""

    LABELS = ("AX", "AY", "AZ", "GX", "GY", "GZ")

    def __init__(self, master: tk.Widget, width: int = 350, height: int = 144, **kwargs: Any) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            bg=COL_INPUT,
            highlightthickness=1,
            highlightbackground=COL_BORDER,
            bd=0,
            **kwargs,
        )
        self._img_w = width
        self._bars: List[Tuple[int, int, int, float]] = []
        self._imu_ema: Optional[List[float]] = None
        self._imu_shown: Optional[List[int]] = None
        mid_x = 188
        for idx, name in enumerate(self.LABELS):
            y = 14 + idx * 21
            self.create_text(14, y + 5, text=name, fill=COL_MUTED, anchor=tk.W, font=("Consolas", 8, "bold"))
            self.create_rectangle(52, y, 324, y + 10, fill="#161E2B", outline=COL_BORDER)
            self.create_line(mid_x, y, mid_x, y + 10, fill="#38475D")
            bar = self.create_rectangle(mid_x, y + 1, mid_x, y + 9, fill=COL_CYAN, outline="")
            val_txt = self.create_text(330, y + 5, text="   0", fill=COL_TEXT, anchor=tk.W, font=("Consolas", 8))
            self._bars.append((bar, val_txt, y, float(mid_x)))

    def update_imu(self, imu_raw: Tuple[int, ...]) -> None:
        mid_x = 188.0
        half_span = 134.0
        n = min(6, len(imu_raw))
        if self._imu_ema is None:
            self._imu_ema = [float(imu_raw[i]) for i in range(n)]
            self._imu_shown = [int(imu_raw[i]) for i in range(n)]
        for idx in range(n):
            bar, val_txt, y, _ = self._bars[idx]
            raw = float(imu_raw[idx])
            ema = self._imu_ema[idx] * 0.72 + raw * 0.28
            self._imu_ema[idx] = ema
            step_thr = 42.0 if idx < 3 else 6.0
            if abs(ema - self._imu_shown[idx]) >= step_thr:
                self._imu_shown[idx] = int(round(ema))
            shown = self._imu_shown[idx]
            # Calibrated D10 scales: Accel +-4096/g, Gyro +-2000 LSB full bar (gate rest gyro noise)
            scale = 4096.0 if idx < 3 else 2000.0
            bar_val = 0.0 if (idx >= 3 and abs(ema) <= 20.0) else ema
            norm = max(-1.0, min(1.0, bar_val / scale))
            dx = norm * half_span
            if dx >= 0:
                self.coords(bar, mid_x, y + 1, mid_x + dx, y + 9)
                self.itemconfig(bar, fill=COL_CYAN if idx < 3 else "#60A5FA")
            else:
                self.coords(bar, mid_x + dx, y + 1, mid_x, y + 9)
                self.itemconfig(bar, fill="#F59E0B" if idx < 3 else "#A78BFA")
            self.itemconfig(val_txt, text=f"{shown:+6d}"[:6])
