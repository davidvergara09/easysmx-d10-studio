"""Desktop GUI ('EasySMX D10 Studio') with live controller preview and USB hot-plug recovery."""

from __future__ import annotations

import ctypes
import math
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from typing import Any, Callable, Dict, List, Optional, Tuple

from .artwork import (
    COL_ACCENT,
    COL_BORDER,
    COL_CARD_BG,
    COL_CYAN,
    COL_DANGER,
    COL_ELEVATED,
    COL_INPUT,
    COL_MUTED,
    COL_STAGE_BG,
    COL_SUCCESS,
    COL_TEXT,
    COL_WARNING,
    D10ControllerPreview,
)
from .hid_win32 import DevicePresence
from .protocol import (
    BUTTON_BY_CODE,
    BackButtonMacro,
    ControllerProfile,
    D10Client,
    MACRO_TRIGGER_MODES,
    MacroStep,
    RGB_MODES,
    RGB_PRESETS,
    RgbConfig,
    RumbleConfig,
    STANDARD_BUTTON_SPECS,
    StickConfig,
    TURBO_BUTTON_CODES,
    TURBO_MODES,
    TelemetrySample,
    TriggerConfig,
    TurboEntry,
    btn_label,
    btn_short,
    clamp_int,
)
from .session import ControllerSession, SessionEvent
from .widgets import ImuVisualizer, ModernSlider, ModernToggle, SegmentedPills, StickCurveCanvas

BG_MAIN = COL_STAGE_BG
BG_CARD = COL_CARD_BG
BG_ELEVATED = COL_ELEVATED
BG_INPUT = COL_INPUT
BORDER = COL_BORDER
TEXT_PRIMARY = COL_TEXT
TEXT_MUTED = COL_MUTED
ACCENT = COL_ACCENT
ACCENT_HOVER = "#3B82F6"
CYAN = COL_CYAN
SUCCESS = COL_SUCCESS
WARNING = COL_WARNING
DANGER = COL_DANGER

# Telemetry button mapping: (field_name, mask, display_label, short_tag)
TELEMETRY_BUTTON_BITS: Tuple[Tuple[str, int, str, str], ...] = (
    ("buttons_byte4", 0x10, "A", "A"),
    ("buttons_byte4", 0x20, "B", "B"),
    ("buttons_byte4", 0x40, "X", "X"),
    ("buttons_byte4", 0x80, "Y", "Y"),
    ("buttons_byte5", 0x01, "LB", "LB"),
    ("buttons_byte5", 0x02, "RB", "RB"),
    ("buttons_byte5", 0x04, "LT", "LT"),
    ("buttons_byte5", 0x08, "RT", "RT"),
    ("buttons_byte5", 0x10, "L3", "L3"),
    ("buttons_byte5", 0x20, "R3", "R3"),
    ("buttons_byte4", 0x04, "Select", "-"),
    ("buttons_byte4", 0x08, "Start", "+"),
    ("buttons_byte5", 0x40, "Up", "↑"),
    ("buttons_byte5", 0x80, "Down", "↓"),
    ("buttons_byte6", 0x01, "Left", "←"),
    ("buttons_byte6", 0x02, "Right", "→"),
    ("buttons_byte6", 0x40, "Home", "H"),
)

# Maps controller preview hit IDs -> STANDARD_BUTTON_SPECS key / special panel
PREVIEW_TO_BUTTON_KEY: Dict[str, str] = {
    "A": "A",
    "B": "B",
    "X": "X",
    "Y": "Y",
    "LB": "LB",
    "RB": "RB",
    "LT": "LT",
    "RT": "RT",
    "LS": "L3",
    "RS": "R3",
    "Select": "Select",
    "Start": "Start",
    "D_UP": "Up",
    "D_DOWN": "Down",
    "D_LEFT": "Left",
    "D_RIGHT": "Right",
}


def _enable_windows_chrome(root: tk.Tk) -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


class MacroStepDialog(tk.Toplevel):
    """Modal editor for a single M1/M2 macro or chord step."""

    def __init__(self, master: tk.Widget, initial: Optional[MacroStep] = None) -> None:
        super().__init__(master)
        self.title("Editar paso de macro")
        self.configure(bg=BG_CARD)
        self.resizable(False, False)
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.result: Optional[MacroStep] = None

        init = initial or MacroStep(buttons=[0xA0], hold_ms=50, wait_ms=50)
        self._btn_vars: Dict[int, tk.BooleanVar] = {}

        frm = tk.Frame(self, bg=BG_CARD, padx=18, pady=14)
        frm.pack(fill=tk.BOTH, expand=True)

        tk.Label(
            frm,
            text="Selecciona uno o varios botones simultáneos para este paso:",
            bg=BG_CARD,
            fg=TEXT_PRIMARY,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor=tk.W, pady=(0, 8))

        grid = tk.Frame(frm, bg=BG_CARD)
        grid.pack(fill=tk.X, pady=(0, 10))
        for idx, spec in enumerate(STANDARD_BUTTON_SPECS):
            var = tk.BooleanVar(value=(spec.code in init.buttons))
            self._btn_vars[spec.code] = var
            cb = ttk.Checkbutton(
                grid,
                text=f"{spec.short} ({spec.key})",
                variable=var,
                style="Card.TCheckbutton",
            )
            cb.grid(row=idx // 4, column=idx % 4, sticky="ew", padx=6, pady=4)

        timing = tk.Frame(frm, bg=BG_CARD)
        timing.pack(fill=tk.X, pady=(4, 14))
        tk.Label(timing, text="Pulsación (ms, min 10):", bg=BG_CARD, fg=TEXT_MUTED).grid(row=0, column=0, sticky=tk.W, padx=(0, 6))
        self._hold_var = tk.IntVar(value=max(10, init.hold_ms))
        tk.Spinbox(
            timing, from_=10, to=60000, increment=10, textvariable=self._hold_var,
            width=8, bg=BG_INPUT, fg=TEXT_PRIMARY, buttonbackground=BG_ELEVATED, relief=tk.FLAT,
        ).grid(row=0, column=1, padx=(0, 16))

        tk.Label(timing, text="Espera tras soltar (ms, min 10):", bg=BG_CARD, fg=TEXT_MUTED).grid(row=0, column=2, sticky=tk.W, padx=(0, 6))
        self._wait_var = tk.IntVar(value=max(10, init.wait_ms))
        tk.Spinbox(
            timing, from_=10, to=60000, increment=10, textvariable=self._wait_var,
            width=8, bg=BG_INPUT, fg=TEXT_PRIMARY, buttonbackground=BG_ELEVATED, relief=tk.FLAT,
        ).grid(row=0, column=3)

        btns = tk.Frame(frm, bg=BG_CARD)
        btns.pack(fill=tk.X)
        ttk.Button(btns, text="Cancelar", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(btns, text="Guardar paso", style="Accent.TButton", command=self._save).pack(side=tk.RIGHT)

    def _save(self) -> None:
        chosen = [code for code, v in self._btn_vars.items() if v.get()]
        if not chosen:
            messagebox.showwarning("Sin botones", "Selecciona al menos un botón para el paso.", parent=self)
            return
        try:
            hold = max(10, int(self._hold_var.get()))
            wait = max(10, int(self._wait_var.get()))
        except Exception:
            hold, wait = 50, 50
        self.result = MacroStep(buttons=chosen, hold_ms=hold, wait_ms=wait)
        self.destroy()


class BackButtonPanel(tk.Frame):
    """Unified card editor for M1 or M2 supporting Off, Single Remap, Chord, or 16-step Macro."""

    def __init__(
        self,
        master: tk.Widget,
        button_code: int,
        title: str,
        on_change: Callable[[], None],
    ) -> None:
        super().__init__(master, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        self.button_code = button_code
        self.on_change = on_change
        self._loading = False
        self._steps: List[MacroStep] = []

        hdr = tk.Frame(self, bg=BG_CARD)
        hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(hdr, text=title, bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
        self._summary_lbl = tk.Label(
            hdr, text="Sin asignar", bg=BG_ELEVATED, fg=CYAN, padx=8, pady=2, font=("Segoe UI", 8, "bold")
        )
        self._summary_lbl.pack(side=tk.RIGHT)

        self._mode_pills = SegmentedPills(
            self,
            items=[
                ("off", "Apagado"),
                ("remap", "1 Botón"),
                ("chord", "Combo"),
                ("macro", "Macro"),
            ],
            initial="remap",
            on_select=lambda _k: self._on_mode_switch(),
            padx_btn=9,
            pady_btn=3,
            font_size=8,
        )
        self._mode_pills.pack(fill=tk.X, pady=(0, 8))

        self._body = tk.Frame(self, bg=BG_CARD)
        self._body.pack(fill=tk.BOTH, expand=True)

        # Single remap frame
        self._frm_remap = tk.Frame(self._body, bg=BG_CARD)
        tk.Label(self._frm_remap, text="Botón activado al pulsar esta palanca:", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 8)).pack(anchor=tk.W, pady=(2, 4))
        self._target_options = [(b.code, b.label) for b in STANDARD_BUTTON_SPECS]
        self._remap_var = tk.StringVar(value=self._target_options[0][1])
        self._remap_combo = ttk.Combobox(
            self._frm_remap,
            textvariable=self._remap_var,
            values=[lbl for _, lbl in self._target_options],
            state="readonly",
            width=26,
        )
        self._remap_combo.pack(anchor=tk.W, fill=tk.X, pady=(0, 4))
        self._remap_combo.bind("<<ComboboxSelected>>", lambda _e: self._notify())

        # Chord frame (1 step, multiple buttons)
        self._frm_chord = tk.Frame(self._body, bg=BG_CARD)
        tk.Label(self._frm_chord, text="Pulsación simultánea al presionar:", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 8)).pack(anchor=tk.W, pady=(0, 4))
        chord_grid = tk.Frame(self._frm_chord, bg=BG_CARD)
        chord_grid.pack(fill=tk.X)
        self._chord_vars: Dict[int, tk.BooleanVar] = {}
        self._chord_chips: Dict[int, tk.Label] = {}
        for i, spec in enumerate(STANDARD_BUTTON_SPECS):
            v = tk.BooleanVar(value=False)
            self._chord_vars[spec.code] = v
            chip = tk.Label(
                chord_grid,
                text=spec.short,
                bg=BG_ELEVATED,
                fg=TEXT_MUTED,
                padx=4,
                pady=3,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
            )
            chip.grid(row=i // 6, column=i % 6, padx=2, pady=2, sticky="ew")
            chip.bind("<Button-1>", lambda _e, c=spec.code: self._toggle_chord_chip(c))
            self._chord_chips[spec.code] = chip
        for col_i in range(6):
            chord_grid.columnconfigure(col_i, weight=1)

        # Macro frame
        self._frm_macro = tk.Frame(self._body, bg=BG_CARD)
        trig_row = tk.Frame(self._frm_macro, bg=BG_CARD)
        trig_row.pack(fill=tk.X, pady=(0, 5))
        tk.Label(trig_row, text="Disparo:", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(0, 6))
        self._trig_options = list(MACRO_TRIGGER_MODES.items())
        self._trig_var = tk.StringVar(value=MACRO_TRIGGER_MODES[1])
        self._trig_combo = ttk.Combobox(
            trig_row,
            textvariable=self._trig_var,
            values=[lbl for _, lbl in self._trig_options],
            state="readonly",
            width=24,
        )
        self._trig_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._trig_combo.bind("<<ComboboxSelected>>", lambda _e: self._notify())

        self._step_list = tk.Listbox(
            self._frm_macro,
            height=4,
            bg=BG_INPUT,
            fg=TEXT_PRIMARY,
            selectbackground=ACCENT,
            highlightthickness=1,
            highlightbackground=BORDER,
            bd=0,
            font=("Consolas", 8),
        )
        self._step_list.pack(fill=tk.BOTH, expand=True, pady=(0, 6))

        step_bar = tk.Frame(self._frm_macro, bg=BG_CARD)
        step_bar.pack(fill=tk.X)
        ttk.Button(step_bar, text="+ Paso", command=self._add_step).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(step_bar, text="Editar", command=self._edit_step).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(step_bar, text="Quitar", command=self._del_step).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(step_bar, text="↑", width=3, command=lambda: self._move_step(-1)).pack(side=tk.LEFT, padx=(0, 2))
        ttk.Button(step_bar, text="↓", width=3, command=lambda: self._move_step(1)).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(step_bar, text="Vaciar", command=self._clear_steps).pack(side=tk.RIGHT)

        self._show_active_frame()

    def set_highlight(self, highlighted: bool) -> None:
        self.config(highlightbackground=CYAN if highlighted else BORDER, highlightthickness=2 if highlighted else 1)

    def _toggle_chord_chip(self, code: int) -> None:
        v = self._chord_vars[code]
        v.set(not v.get())
        self._refresh_chord_chips()
        self._notify()

    def _refresh_chord_chips(self) -> None:
        for code, v in self._chord_vars.items():
            on = v.get()
            self._chord_chips[code].config(bg=ACCENT if on else BG_ELEVATED, fg="#FFFFFF" if on else TEXT_MUTED)

    def summary_short(self) -> str:
        m = self._mode_pills.current
        if m == "off":
            return "Libre"
        if m == "remap":
            lbl = self._remap_var.get().split(" ")[0]
            return f"→ {lbl}"
        if m == "chord":
            btns = [btn_short(c) for c, v in self._chord_vars.items() if v.get()]
            txt = "+".join(btns)
            return f"→ {txt[:10]}" if txt else "(vacío)"
        return f"Macro ({len(self._steps)}p)"

    def _show_active_frame(self) -> None:
        for f in (self._frm_remap, self._frm_chord, self._frm_macro):
            f.pack_forget()
        m = self._mode_pills.current
        if m == "remap":
            self._frm_remap.pack(fill=tk.X)
        elif m == "chord":
            self._frm_chord.pack(fill=tk.X)
        elif m == "macro":
            self._frm_macro.pack(fill=tk.BOTH, expand=True)
        self._refresh_summary()

    def _on_mode_switch(self) -> None:
        self._show_active_frame()
        self._notify()

    def _notify(self) -> None:
        self._refresh_summary()
        if not self._loading:
            self.on_change()

    def _refresh_summary(self) -> None:
        m = self._mode_pills.current
        if m == "off":
            self._summary_lbl.config(text="Sin asignar", fg=TEXT_MUTED)
        elif m == "remap":
            lbl = self._remap_var.get().split(" ")[0]
            self._summary_lbl.config(text=f"→ {lbl}", fg=CYAN)
        elif m == "chord":
            btns = [btn_short(c) for c, v in self._chord_vars.items() if v.get()]
            self._summary_lbl.config(text=" + ".join(btns) if btns else "(vacío)", fg=CYAN)
        else:
            self._summary_lbl.config(text=f"Macro ({len(self._steps)} pasos)", fg=CYAN)

    def _refresh_step_listbox(self) -> None:
        self._step_list.delete(0, tk.END)
        for i, st in enumerate(self._steps, 1):
            btns = " + ".join(btn_short(c) for c in st.buttons)
            self._step_list.insert(tk.END, f"{i:02d}. {btns:<14} | {st.hold_ms:4d}ms / {st.wait_ms:4d}ms")

    def _add_step(self) -> None:
        if len(self._steps) >= 16:
            messagebox.showinfo("Límite alcanzado", "El mando admite máximo 16 pasos por macro.", parent=self)
            return
        dlg = MacroStepDialog(self)
        self.wait_window(dlg)
        if dlg.result:
            self._steps.append(dlg.result)
            self._refresh_step_listbox()
            self._notify()

    def _edit_step(self) -> None:
        sel = self._step_list.curselection()
        if not sel:
            return
        idx = sel[0]
        dlg = MacroStepDialog(self, self._steps[idx])
        self.wait_window(dlg)
        if dlg.result:
            self._steps[idx] = dlg.result
            self._refresh_step_listbox()
            self._step_list.selection_set(idx)
            self._notify()

    def _del_step(self) -> None:
        sel = self._step_list.curselection()
        if not sel:
            return
        self._steps.pop(sel[0])
        self._refresh_step_listbox()
        self._notify()

    def _move_step(self, delta: int) -> None:
        sel = self._step_list.curselection()
        if not sel:
            return
        idx = sel[0]
        nxt = idx + delta
        if 0 <= nxt < len(self._steps):
            self._steps[idx], self._steps[nxt] = self._steps[nxt], self._steps[idx]
            self._refresh_step_listbox()
            self._step_list.selection_set(nxt)
            self._notify()

    def _clear_steps(self) -> None:
        self._steps.clear()
        self._refresh_step_listbox()
        self._notify()

    def load_from_profile(self, prof: ControllerProfile) -> None:
        self._loading = True
        try:
            macro = prof.macros.get(self.button_code, BackButtonMacro(self.button_code))
            mapped = prof.remaps.get(self.button_code, self.button_code)
            for v in self._chord_vars.values():
                v.set(False)
            self._steps = []

            if macro.active:
                self._steps = [MacroStep(list(s.buttons), s.hold_ms, s.wait_ms) for s in macro.steps]
                self._trig_var.set(MACRO_TRIGGER_MODES.get(macro.trigger_mode, MACRO_TRIGGER_MODES[1]))
                if len(macro.steps) == 1 and len(macro.steps[0].buttons) > 1 and macro.steps[0].hold_ms <= 50:
                    for c in macro.steps[0].buttons:
                        if c in self._chord_vars:
                            self._chord_vars[c].set(True)
                    self._mode_pills.select("chord", notify=False)
                else:
                    self._mode_pills.select("macro", notify=False)
            elif mapped != self.button_code:
                self._mode_pills.select("remap", notify=False)
                self._remap_var.set(btn_label(mapped))
            else:
                self._mode_pills.select("off", notify=False)

            self._refresh_chord_chips()
            self._refresh_step_listbox()
            self._show_active_frame()
        finally:
            self._loading = False

    def write_to_profile(self, prof: ControllerProfile) -> None:
        m = self._mode_pills.current
        if m == "off":
            prof.remaps[self.button_code] = self.button_code
            prof.macros[self.button_code] = BackButtonMacro(self.button_code)
        elif m == "remap":
            lbl = self._remap_var.get()
            target = next((c for c, text in self._target_options if text == lbl), self.button_code)
            prof.remaps[self.button_code] = target
            prof.macros[self.button_code] = BackButtonMacro(self.button_code)
        elif m == "chord":
            chosen = [c for c, v in self._chord_vars.items() if v.get()]
            prof.remaps[self.button_code] = self.button_code
            if len(chosen) == 1:
                prof.remaps[self.button_code] = chosen[0]
                prof.macros[self.button_code] = BackButtonMacro(self.button_code)
            elif len(chosen) > 1:
                prof.macros[self.button_code] = BackButtonMacro(
                    button_code=self.button_code,
                    trigger_mode=0,
                    steps=[MacroStep(buttons=chosen, hold_ms=30, wait_ms=10)],
                )
            else:
                prof.macros[self.button_code] = BackButtonMacro(self.button_code)
        else:  # macro
            prof.remaps[self.button_code] = self.button_code
            t_lbl = self._trig_var.get()
            t_mode = next((k for k, v in self._trig_options if v == t_lbl), 1)
            prof.macros[self.button_code] = BackButtonMacro(
                button_code=self.button_code,
                trigger_mode=t_mode,
                steps=[MacroStep(list(s.buttons), s.hold_ms, s.wait_ms) for s in self._steps],
            )


class D10ConfiguratorApp:
    """EasySMX D10 Studio main window with hardware preview & hot-plug USB recovery."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("EasySMX D10 Studio")
        self.root.geometry("1240x815")
        self.root.minsize(1080, 735)
        self.root.configure(bg=BG_MAIN)
        _enable_windows_chrome(self.root)

        self._ui_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._stop_watcher = threading.Event()
        self.dirty_ram = False
        self.dirty_flash = False
        self._has_unsaved_edits = False
        self._loading_ui = False
        self._closing = False
        self._busy_cmd = False
        self._rgb_preview_after_id: Optional[str] = None
        self._rumble_flash_after_id: Optional[str] = None
        self._last_telem_seq = -1
        self._active_tab_key = "buttons"
        self._highlighted_remap_code: Optional[int] = None

        self.session = ControllerSession(on_connection_event=self._post_session_event)
        self.profile = ControllerProfile()

        self._configure_styles()
        self._build_layout()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._start_loops()
        self.reconnect_async()

    def _configure_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(".", background=BG_MAIN, foreground=TEXT_PRIMARY, font=("Segoe UI", 9))
        style.configure("TFrame", background=BG_MAIN)
        style.configure("Card.TFrame", background=BG_CARD)
        style.configure(
            "TButton",
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            bordercolor=BORDER,
            focusthickness=0,
            padding=(11, 6),
            font=("Segoe UI", 9),
        )
        style.map("TButton", background=[("active", "#263348"), ("disabled", "#141A24")], foreground=[("disabled", "#4E5C70")])
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            padding=(13, 6),
        )
        style.map("Accent.TButton", background=[("active", ACCENT_HOVER), ("disabled", "#172D52")], foreground=[("disabled", "#6B83A8")])
        style.configure(
            "Success.TButton",
            background="#0E9F6E",
            foreground="#FFFFFF",
            font=("Segoe UI", 9, "bold"),
            padding=(14, 6),
        )
        style.map("Success.TButton", background=[("active", SUCCESS), ("disabled", "#133529")], foreground=[("disabled", "#5E8B7B")])
        style.configure(
            "Danger.TButton",
            background="#7F1D1D",
            foreground="#FEE2E2",
            padding=(11, 6),
        )
        style.map("Danger.TButton", background=[("active", DANGER), ("disabled", "#34161A")])
        style.configure(
            "TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_ELEVATED,
            foreground=TEXT_PRIMARY,
            arrowcolor=CYAN,
            bordercolor=BORDER,
            padding=4,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", BG_INPUT)],
            selectbackground=[("readonly", ACCENT)],
            selectforeground=[("readonly", "#FFFFFF")],
        )
        style.configure(
            "Card.TCheckbutton",
            background=BG_CARD,
            foreground=TEXT_PRIMARY,
            indicatorcolor=BG_INPUT,
            indicatorrelief=tk.SOLID,
            padding=(4, 2),
        )
        style.map(
            "Card.TCheckbutton",
            background=[("active", BG_CARD)],
            indicatorcolor=[("selected", CYAN), ("!selected", BG_INPUT)],
        )

    def _build_layout(self) -> None:
        # ---- Top Header Bar ----
        self._hdr = tk.Frame(self.root, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=9)
        self._hdr.pack(fill=tk.X, padx=12, pady=(10, 6))

        brand = tk.Frame(self._hdr, bg=BG_CARD)
        brand.pack(side=tk.LEFT)
        logo_pill = tk.Label(
            brand, text="D10", bg=ACCENT, fg="#FFFFFF", padx=8, pady=4, font=("Segoe UI", 10, "bold")
        )
        logo_pill.pack(side=tk.LEFT, padx=(0, 10))
        titles = tk.Frame(brand, bg=BG_CARD)
        titles.pack(side=tk.LEFT)
        tk.Label(titles, text="EasySMX D10 Studio", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 13, "bold")).pack(anchor=tk.W)
        self._sub_lbl = tk.Label(
            titles,
            text="Configuración USB D-Input (MI_02 · Protección Anti-Brick activa)",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=("Segoe UI", 8),
        )
        self._sub_lbl.pack(anchor=tk.W)

        right = tk.Frame(self._hdr, bg=BG_CARD)
        right.pack(side=tk.RIGHT)
        self._conn_badge = tk.Label(
            right,
            text="● Buscando mando...",
            bg=BG_ELEVATED,
            fg=TEXT_MUTED,
            padx=12,
            pady=5,
            font=("Segoe UI", 9, "bold"),
        )
        self._conn_badge.pack(side=tk.LEFT, padx=(0, 8))
        self._batt_lbl = tk.Label(
            right,
            text="Batería --",
            bg=BG_ELEVATED,
            fg=TEXT_MUTED,
            padx=10,
            pady=5,
            font=("Segoe UI", 9),
        )
        self._batt_lbl.pack(side=tk.LEFT, padx=(0, 10))
        ttk.Button(right, text="Reconectar / Leer", command=self.reconnect_async).pack(side=tk.LEFT)

        # ---- Conditional USB Mode Banner ----
        self._banner = tk.Frame(self.root, bg="#362409", highlightbackground=WARNING, highlightthickness=1, padx=14, pady=7)
        self._banner_lbl = tk.Label(
            self._banner, text="", bg="#362409", fg="#FDE68A",
            justify=tk.LEFT, anchor=tk.W, font=("Segoe UI", 9),
        )
        self._banner_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Button(self._banner, text="Comprobar ahora", command=self.reconnect_async).pack(side=tk.RIGHT, padx=(10, 0))

        # ---- Center Split Stage (Left Hardware Preview + Right Tabs) ----
        self._main_split = tk.Frame(self.root, bg=BG_MAIN)
        self._main_split.pack(fill=tk.BOTH, expand=True, padx=12, pady=4)
        self._main_split.columnconfigure(0, weight=0)
        self._main_split.columnconfigure(1, weight=1)
        self._main_split.rowconfigure(0, weight=1)

        self._build_left_hardware_stage()
        self._build_right_workspace()

        # ---- Footer Action Bar ----
        ftr = tk.Frame(self.root, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=8)
        ftr.pack(fill=tk.X, padx=12, pady=(4, 10))

        self._state_lbl = tk.Label(ftr, text="Listo.", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 9, "bold"))
        self._state_lbl.pack(side=tk.LEFT)

        ttk.Button(ftr, text="Exportar JSON", command=self._export_profile).pack(side=tk.LEFT, padx=(16, 4))
        ttk.Button(ftr, text="Importar JSON", command=self._import_profile).pack(side=tk.LEFT, padx=4)
        ttk.Button(ftr, text="Fábrica...", style="Danger.TButton", command=self._confirm_factory_reset).pack(side=tk.LEFT, padx=(10, 0))

        self._btn_flash = ttk.Button(
            ftr, text="Guardar en Flash (Permanente)", style="Success.TButton", command=self._save_flash_async
        )
        self._btn_flash.pack(side=tk.RIGHT, padx=(8, 0))
        self._btn_apply = ttk.Button(
            ftr, text="Aplicar ahora (Solo RAM)", style="Accent.TButton", command=self._apply_ram_async
        )
        self._btn_apply.pack(side=tk.RIGHT)

    # ---- Left Persistent Hardware Stage ----

    def _build_left_hardware_stage(self) -> None:
        stage = tk.Frame(
            self._main_split,
            bg=BG_CARD,
            highlightbackground=BORDER,
            highlightthickness=1,
            width=422,
            padx=12,
            pady=10,
        )
        stage.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        stage.grid_propagate(False)

        top_bar = tk.Frame(stage, bg=BG_CARD)
        top_bar.pack(fill=tk.X, pady=(0, 8))
        tk.Label(top_bar, text="Previsualización D10", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
        self._view_pills = SegmentedPills(
            top_bar,
            items=[("front", "Frontal"), ("rear", "Trasera M1/M2")],
            initial="front",
            on_select=self._on_preview_side_changed,
            padx_btn=8,
            pady_btn=3,
            font_size=8,
        )
        self._view_pills.pack(side=tk.RIGHT)

        # Interactive Pillow Hardware Preview
        self._preview = D10ControllerPreview(
            stage,
            on_select_control=self._on_preview_control_clicked,
        )
        self._preview.pack(pady=(2, 6))

        # Preview options strip
        opt_row = tk.Frame(stage, bg=BG_CARD)
        opt_row.pack(fill=tk.X, pady=(0, 8))
        self._show_dock_var = tk.BooleanVar(value=False)
        ModernToggle(
            opt_row,
            "Base de carga RGB (Dock)",
            self._show_dock_var,
            command=lambda: self._preview.set_show_dock(self._show_dock_var.get()),
            bg=BG_CARD,
            font_size=8,
        ).pack(side=tk.LEFT)
        tk.Label(
            opt_row,
            text="Haz clic en un botón",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            font=("Segoe UI", 8),
        ).pack(side=tk.RIGHT)

        # Lower Left Live Mini Telemetry & Active Profile Card
        tele_card = tk.Frame(stage, bg=BG_INPUT, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=8)
        tele_card.pack(fill=tk.BOTH, expand=True)

        thdr = tk.Frame(tele_card, bg=BG_INPUT)
        thdr.pack(fill=tk.X, pady=(0, 6))
        tk.Label(thdr, text="Telemetría y Resumen en Vivo", bg=BG_INPUT, fg=CYAN, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        self._stage_rgb_lbl = tk.Label(thdr, text="RGB: --", bg=BG_INPUT, fg=TEXT_MUTED, font=("Segoe UI", 8))
        self._stage_rgb_lbl.pack(side=tk.RIGHT)

        # Analog readout row: LS, RS, LT, RT
        ax_row = tk.Frame(tele_card, bg=BG_INPUT)
        ax_row.pack(fill=tk.X, pady=(0, 6))
        self._stage_ls_lbl = tk.Label(ax_row, text="LS (128,128)", bg=BG_ELEVATED, fg=TEXT_PRIMARY, padx=6, pady=3, font=("Consolas", 8))
        self._stage_ls_lbl.pack(side=tk.LEFT, padx=(0, 6))
        self._stage_rs_lbl = tk.Label(ax_row, text="RS (128,128)", bg=BG_ELEVATED, fg=TEXT_PRIMARY, padx=6, pady=3, font=("Consolas", 8))
        self._stage_rs_lbl.pack(side=tk.LEFT, padx=(0, 6))
        self._stage_trig_lbl = tk.Label(ax_row, text="LT:  0  RT:  0", bg=BG_ELEVATED, fg=CYAN, padx=6, pady=3, font=("Consolas", 8, "bold"))
        self._stage_trig_lbl.pack(side=tk.RIGHT)

        # Live Trigger progress bars
        self._trig_canvas = tk.Canvas(tele_card, width=370, height=16, bg=BG_INPUT, highlightthickness=0, bd=0)
        self._trig_canvas.pack(fill=tk.X, pady=(0, 6))
        self._trig_canvas.create_rectangle(2, 3, 180, 12, fill="#182130", outline=BORDER)
        self._trig_canvas.create_rectangle(192, 3, 370, 12, fill="#182130", outline=BORDER)
        self._stage_lt_bar = self._trig_canvas.create_rectangle(2, 3, 2, 12, fill=CYAN, outline="")
        self._stage_rt_bar = self._trig_canvas.create_rectangle(192, 3, 192, 12, fill=CYAN, outline="")

        # Pressed button pills bar
        self._stage_btn_pills: Dict[str, tk.Label] = {}
        btn_bar = tk.Frame(tele_card, bg=BG_INPUT)
        btn_bar.pack(fill=tk.X, pady=(0, 6))
        for i, (_, _, name, short) in enumerate(TELEMETRY_BUTTON_BITS):
            lbl = tk.Label(btn_bar, text=short, width=3, bg=BG_ELEVATED, fg=TEXT_MUTED, font=("Segoe UI", 8, "bold"), pady=2)
            lbl.grid(row=i // 9, column=i % 9, padx=2, pady=2, sticky="ew")
            self._stage_btn_pills[name] = lbl
        for c in range(9):
            btn_bar.columnconfigure(c, weight=1)

        # Back paddles summary row
        m_row = tk.Frame(tele_card, bg=BG_INPUT)
        m_row.pack(fill=tk.X)
        self._stage_m1_lbl = tk.Label(m_row, text="M1: --", bg=BG_ELEVATED, fg=TEXT_PRIMARY, padx=8, pady=3, font=("Segoe UI", 8, "bold"))
        self._stage_m1_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        self._stage_m2_lbl = tk.Label(m_row, text="M2: --", bg=BG_ELEVATED, fg=TEXT_PRIMARY, padx=8, pady=3, font=("Segoe UI", 8, "bold"))
        self._stage_m2_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 0))

    # ---- Right Contextual Workspace ----

    def _build_right_workspace(self) -> None:
        ws = tk.Frame(self._main_split, bg=BG_MAIN)
        ws.grid(row=0, column=1, sticky="nsew")
        ws.rowconfigure(1, weight=1)
        ws.columnconfigure(0, weight=1)

        nav_bar = tk.Frame(ws, bg=BG_MAIN)
        nav_bar.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._nav_pills = SegmentedPills(
            nav_bar,
            items=[
                ("buttons", "Botones y M1 / M2"),
                ("rgb", "Iluminación RGB"),
                ("tuning", "Sticks, Gatillos y Motor"),
                ("advanced", "Turbo, IMU y Modos USB"),
            ],
            initial="buttons",
            on_select=self._switch_tab,
            padx_btn=14,
            pady_btn=6,
            font_size=9,
        )
        self._nav_pills.pack(fill=tk.X)

        self._tab_container = tk.Frame(ws, bg=BG_MAIN)
        self._tab_container.grid(row=1, column=0, sticky="nsew")
        self._tab_container.rowconfigure(0, weight=1)
        self._tab_container.columnconfigure(0, weight=1)

        self._tab_frames: Dict[str, tk.Frame] = {
            "buttons": tk.Frame(self._tab_container, bg=BG_MAIN),
            "rgb": tk.Frame(self._tab_container, bg=BG_MAIN),
            "tuning": tk.Frame(self._tab_container, bg=BG_MAIN),
            "advanced": tk.Frame(self._tab_container, bg=BG_MAIN),
        }
        for f in self._tab_frames.values():
            f.grid(row=0, column=0, sticky="nsew")

        self._build_tab_buttons()
        self._build_tab_rgb()
        self._build_tab_tuning()
        self._build_tab_advanced()
        self._switch_tab("buttons")

    def _switch_tab(self, key: str) -> None:
        if key not in self._tab_frames:
            return
        self._active_tab_key = key
        self._tab_frames[key].tkraise()
        # Smartly switch preview to rear when user opens back paddles? Let's keep user toggle respected,
        # only highlight relevant state without forcing view away unexpectedly.

    # ---- Tab 1: Back Buttons & General Remap ----

    def _build_tab_buttons(self) -> None:
        tab = self._tab_frames["buttons"]
        tab.rowconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)

        self._m2_panel = BackButtonPanel(tab, 0x02, "Palanca Trasera M2 (Izq. al voltear)", self._on_back_panel_changed)
        self._m2_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 8))

        self._m1_panel = BackButtonPanel(tab, 0x01, "Palanca Trasera M1 (Der. al voltear)", self._on_back_panel_changed)
        self._m1_panel.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 8))

        remap_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
        remap_card.grid(row=1, column=0, columnspan=2, sticky="nsew")

        r_hdr = tk.Frame(remap_card, bg=BG_CARD)
        r_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(r_hdr, text="Mapeo general de botones (16 entradas)", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
        tk.Label(r_hdr, text="· Selecciona cualquier botón en el mando para resaltarlo", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 8)).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(r_hdr, text="Restaurar 1:1", command=self._reset_remaps_1to1).pack(side=tk.RIGHT)

        grid = tk.Frame(remap_card, bg=BG_CARD)
        grid.pack(fill=tk.BOTH, expand=True)
        self._remap_vars: Dict[int, tk.StringVar] = {}
        self._remap_badges: Dict[int, tk.Label] = {}
        self._remap_choices = [(b.code, b.label) for b in STANDARD_BUTTON_SPECS]
        labels = [lbl for _, lbl in self._remap_choices]

        for idx, spec in enumerate(STANDARD_BUTTON_SPECS):
            row_f = tk.Frame(grid, bg=BG_CARD)
            row_f.grid(row=idx % 8, column=idx // 8, sticky="ew", padx=6, pady=3)
            tag = tk.Label(
                row_f, text=f"{spec.short:3s}", width=5, bg=BG_ELEVATED, fg=CYAN, font=("Segoe UI", 8, "bold"), pady=3
            )
            tag.pack(side=tk.LEFT, padx=(0, 6))
            self._remap_badges[spec.code] = tag
            var = tk.StringVar(value=spec.label)
            self._remap_vars[spec.code] = var
            cb = ttk.Combobox(row_f, textvariable=var, values=labels, state="readonly", width=19)
            cb.pack(side=tk.LEFT, fill=tk.X, expand=True)
            cb.bind("<<ComboboxSelected>>", lambda _e: self._mark_dirty())
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

    # ---- Tab 2: RGB Lighting Studio ----

    def _build_tab_rgb(self) -> None:
        tab = self._tab_frames["rgb"]
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=0)
        tab.rowconfigure(1, weight=1)

        top_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=14)
        top_card.grid(row=0, column=0, sticky="nsew", pady=(0, 10))

        hdr = tk.Frame(top_card, bg=BG_CARD)
        hdr.pack(fill=tk.X, pady=(0, 12))
        tk.Label(hdr, text="Efecto y Dinámica de Iluminación", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
        self._rgb_enabled_var = tk.BooleanVar(value=True)
        ModernToggle(
            hdr, "Iluminación RGB Encendida", self._rgb_enabled_var, command=self._on_rgb_widget_changed, bg=BG_CARD
        ).pack(side=tk.RIGHT)

        # 4 Clickable visual effect mode cards
        self._rgb_mode_items = list(RGB_MODES.items())
        self._rgb_mode_idx = 2
        self._rgb_mode_cards: Dict[int, Tuple[tk.Frame, tk.Label, tk.Label]] = {}
        cards_row = tk.Frame(top_card, bg=BG_CARD)
        cards_row.pack(fill=tk.X, pady=(0, 14))
        mode_descs = {
            0: ("Fijo", "Color uniforme continuo"),
            1: ("Respiración", "Pulso lineal (2s–6s)"),
            2: ("Arcoíris", "Sólido gradual (6s–18s)"),
            3: ("Cascada", "Onda 14 LEDs (1.2s–13.2s)"),
        }
        for col_i, (m_idx, (title, desc)) in enumerate(mode_descs.items()):
            cframe = tk.Frame(
                cards_row, bg=BG_ELEVATED, highlightbackground=BORDER, highlightthickness=1,
                padx=10, pady=8, cursor="hand2",
            )
            cframe.grid(row=0, column=col_i, sticky="ew", padx=4)
            cards_row.columnconfigure(col_i, weight=1)
            tl = tk.Label(cframe, text=title, bg=BG_ELEVATED, fg=TEXT_PRIMARY, font=("Segoe UI", 9, "bold"), cursor="hand2")
            tl.pack(anchor=tk.W)
            dl = tk.Label(cframe, text=desc, bg=BG_ELEVATED, fg=TEXT_MUTED, font=("Segoe UI", 8), cursor="hand2")
            dl.pack(anchor=tk.W)
            for w in (cframe, tl, dl):
                w.bind("<Button-1>", lambda _e, idx=m_idx: self._select_rgb_mode(idx))
            self._rgb_mode_cards[m_idx] = (cframe, tl, dl)

        self._rgb_bright_var = tk.IntVar(value=100)
        self._rgb_speed_var = tk.IntVar(value=50)
        ModernSlider(top_card, "Brillo de LEDs", self._rgb_bright_var, 0, 100, self._on_rgb_widget_changed, bg=BG_CARD).pack(fill=tk.X, pady=4)
        ModernSlider(top_card, "Velocidad efecto", self._rgb_speed_var, 0, 100, self._on_rgb_widget_changed, bg=BG_CARD).pack(fill=tk.X, pady=4)

        # Color Palette Card
        bot_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=16, pady=14)
        bot_card.grid(row=1, column=0, sticky="nsew")

        chdr = tk.Frame(bot_card, bg=BG_CARD)
        chdr.pack(fill=tk.X, pady=(0, 10))
        tk.Label(chdr, text="Color Base (para modo Fijo / Respiración)", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
        self._rgb_hex_lbl = tk.Label(
            chdr, text="#0073FF · R: 0  G: 115  B: 255", bg=BG_INPUT, fg=CYAN,
            padx=10, pady=4, font=("Consolas", 9, "bold"),
        )
        self._rgb_hex_lbl.pack(side=tk.RIGHT)

        self._rgb_r, self._rgb_g, self._rgb_b = 0, 115, 255
        sw_grid = tk.Frame(bot_card, bg=BG_CARD)
        sw_grid.pack(fill=tk.X, pady=(0, 12))
        for idx, (name, (cr, cg, cb)) in enumerate(RGB_PRESETS):
            btn = tk.Button(
                sw_grid,
                text=name,
                bg=f"#{cr:02x}{cg:02x}{cb:02x}",
                fg="#000000" if (cr * 0.3 + cg * 0.59 + cb * 0.11) > 150 else "#FFFFFF",
                relief=tk.FLAT,
                padx=10,
                pady=8,
                cursor="hand2",
                font=("Segoe UI", 9, "bold"),
                command=lambda r=cr, g=cg, b=cb: self._pick_preset_rgb(r, g, b),
            )
            btn.grid(row=idx // 4, column=idx % 4, padx=4, pady=4, sticky="ew")
        for c in range(4):
            sw_grid.columnconfigure(c, weight=1)

        act_row = tk.Frame(bot_card, bg=BG_CARD)
        act_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Button(act_row, text="Elegir color personalizado...", style="Accent.TButton", command=self._choose_custom_color).pack(side=tk.LEFT)

        self._rgb_live_var = tk.BooleanVar(value=True)
        ModernToggle(
            act_row,
            "Aplicar vista previa en tiempo real al mando físico (RAM)",
            self._rgb_live_var,
            bg=BG_CARD,
        ).pack(side=tk.RIGHT)

        tk.Label(
            bot_card,
            text="Nota: La vista previa refleja las dos franjas angulares frontales de 14 LEDs ARGB de los agarres translúcidos del EasySMX D10\n"
            "(más el resplandor sincronizado en V si activas 'Base de carga RGB').",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            justify=tk.LEFT,
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(14, 0))
        self._refresh_rgb_mode_cards()

    # ---- Tab 3: Sticks, Triggers & Rumble ----

    def _build_tab_tuning(self) -> None:
        tab = self._tab_frames["tuning"]
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=3)
        tab.rowconfigure(1, weight=2)

        self._stick_widgets: Dict[str, Dict[str, Any]] = {}
        for col, key, title in ((0, "left_stick", "Stick Izquierdo (LS)"), (1, "right_stick", "Stick Derecho (RS)")):
            card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
            card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 5, 5 if col == 0 else 0), pady=(0, 8))

            top = tk.Frame(card, bg=BG_CARD)
            top.pack(fill=tk.X, pady=(0, 6))
            tk.Label(top, text=title, bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
            ttk.Button(top, text="Lineal", command=lambda k=key: self._apply_stick_preset(k, 10, 100, 30, 30, 70, 70)).pack(side=tk.RIGHT, padx=2)
            ttk.Button(top, text="FPS Precisión", command=lambda k=key: self._apply_stick_preset(k, 6, 100, 35, 20, 75, 58)).pack(side=tk.RIGHT, padx=2)

            graph = StickCurveCanvas(card, f"Curva {title.split()[1]}", width=332, height=116)
            graph.pack(pady=(0, 4))

            sliders = tk.Frame(card, bg=BG_CARD)
            sliders.pack(fill=tk.BOTH, expand=True)

            w = {
                "inner": tk.IntVar(value=10),
                "outer": tk.IntVar(value=100),
                "p1x": tk.IntVar(value=30),
                "p1y": tk.IntVar(value=30),
                "p2x": tk.IntVar(value=70),
                "p2y": tk.IntVar(value=70),
                "inv_x": tk.BooleanVar(value=False),
                "inv_y": tk.BooleanVar(value=False),
                "graph": graph,
            }
            self._stick_widgets[key] = w
            cb_upd = lambda k=key: self._on_stick_changed(k)
            ModernSlider(sliders, "Zona muerta int.", w["inner"], 0, 50, lambda k=key: self._on_stick_changed(k, "inner"), label_width=16, bg=BG_CARD).pack(fill=tk.X, pady=1)
            ModernSlider(sliders, "Límite exterior", w["outer"], 50, 100, lambda k=key: self._on_stick_changed(k, "outer"), label_width=16, bg=BG_CARD).pack(fill=tk.X, pady=1)
            ModernSlider(sliders, "Curva P1 Entrada", w["p1x"], 5, 90, lambda k=key: self._on_stick_changed(k, "p1x"), label_width=16, bg=BG_CARD).pack(fill=tk.X, pady=1)
            ModernSlider(sliders, "Curva P1 Salida", w["p1y"], 0, 100, cb_upd, label_width=16, bg=BG_CARD).pack(fill=tk.X, pady=1)
            ModernSlider(sliders, "Curva P2 Entrada", w["p2x"], 10, 95, lambda k=key: self._on_stick_changed(k, "p2x"), label_width=16, bg=BG_CARD).pack(fill=tk.X, pady=1)
            ModernSlider(sliders, "Curva P2 Salida", w["p2y"], 5, 100, cb_upd, label_width=16, bg=BG_CARD).pack(fill=tk.X, pady=1)

            inv_row = tk.Frame(sliders, bg=BG_CARD)
            inv_row.pack(fill=tk.X, pady=(6, 0))
            ModernToggle(inv_row, "Invertir Eje X", w["inv_x"], command=self._mark_dirty, bg=BG_CARD, font_size=8).pack(side=tk.LEFT, padx=(0, 12))
            ModernToggle(inv_row, "Invertir Eje Y", w["inv_y"], command=self._mark_dirty, bg=BG_CARD, font_size=8).pack(side=tk.LEFT)

        # Bottom Left: Triggers (LT / RT)
        trig_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        trig_card.grid(row=1, column=0, sticky="nsew", padx=(0, 5))
        tk.Label(trig_card, text="Gatillos (LT / RT) · Zona Muerta y Curva", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(0, 6))

        self._trig_vars: Dict[str, Dict[str, tk.IntVar]] = {}
        for side_key, lbl in (("left_trigger", "Gatillo Izq. (LT)"), ("right_trigger", "Gatillo Der. (RT)")):
            box = tk.Frame(trig_card, bg=BG_ELEVATED, padx=8, pady=6)
            box.pack(fill=tk.X, pady=(0, 6))
            hdr = tk.Frame(box, bg=BG_ELEVATED)
            hdr.pack(fill=tk.X)
            tk.Label(hdr, text=lbl, bg=BG_ELEVATED, fg=CYAN, font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
            ttk.Button(hdr, text="Hair Trigger FPS", command=lambda sk=side_key: self._set_trig_preset(sk, 2, 35)).pack(side=tk.RIGHT, padx=2)
            ttk.Button(hdr, text="Estándar", command=lambda sk=side_key: self._set_trig_preset(sk, 8, 95)).pack(side=tk.RIGHT, padx=2)

            vdict = {
                "min": tk.IntVar(value=8),
                "max": tk.IntVar(value=95),
                "p1x": tk.IntVar(value=30),
                "p1y": tk.IntVar(value=30),
                "p2x": tk.IntVar(value=70),
                "p2y": tk.IntVar(value=70),
            }
            self._trig_vars[side_key] = vdict
            r1 = tk.Frame(box, bg=BG_ELEVATED)
            r1.pack(fill=tk.X, pady=(4, 0))
            for idx_col, (txt, vn, lo, hi) in enumerate((("Min%", "min", 0, 80), ("Max%", "max", 20, 100), ("P1X", "p1x", 0, 100), ("P1Y", "p1y", 0, 100), ("P2X", "p2x", 0, 100), ("P2Y", "p2y", 0, 100))):
                cell = tk.Frame(r1, bg=BG_ELEVATED)
                cell.grid(row=0, column=idx_col, sticky="ew", padx=2)
                r1.columnconfigure(idx_col, weight=1)
                tk.Label(cell, text=txt, bg=BG_ELEVATED, fg=TEXT_MUTED, font=("Segoe UI", 7, "bold")).pack(anchor=tk.W)
                sp = tk.Spinbox(
                    cell, from_=lo, to=hi, textvariable=vdict[vn], width=4,
                    bg=BG_INPUT, fg=TEXT_PRIMARY, buttonbackground=BG_CARD, relief=tk.FLAT,
                    command=self._mark_dirty,
                )
                sp.pack(fill=tk.X)

        # Bottom Right: Vibration / Rumble Motors
        vib_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        vib_card.grid(row=1, column=1, sticky="nsew", padx=(5, 0))
        tk.Label(vib_card, text="Motores de Vibración", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(0, 8))

        self._vib_left_var = tk.IntVar(value=100)
        self._vib_right_var = tk.IntVar(value=100)
        ModernSlider(vib_card, "Motor Izq. (Grave)", self._vib_left_var, 0, 100, self._mark_dirty, label_width=17, bg=BG_CARD).pack(fill=tk.X, pady=4)
        ModernSlider(vib_card, "Motor Der. (Agudo)", self._vib_right_var, 0, 100, self._mark_dirty, label_width=17, bg=BG_CARD).pack(fill=tk.X, pady=4)

        vbtn_row = tk.Frame(vib_card, bg=BG_CARD)
        vbtn_row.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(vbtn_row, text="Probar vibración ahora (RAM)", style="Accent.TButton", command=self._test_rumble_async).pack(anchor=tk.W)
        tk.Label(
            vib_card,
            text="Motores asimétricos visibles en los agarres translúcidos del mando (0% a 100%).",
            bg=BG_CARD,
            fg=TEXT_MUTED,
            wraplength=320,
            justify=tk.LEFT,
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(8, 0))

    # ---- Tab 4: Turbo, IMU & USB Modes ----

    def _build_tab_advanced(self) -> None:
        tab = self._tab_frames["advanced"]
        tab.columnconfigure(0, weight=1)
        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)

        # Top Left: Turbo Matrix
        turbo_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        turbo_card.grid(row=0, column=0, sticky="nsew", padx=(0, 5), pady=(0, 8))
        t_hdr = tk.Frame(turbo_card, bg=BG_CARD)
        t_hdr.pack(fill=tk.X, pady=(0, 8))
        tk.Label(t_hdr, text="Turbo / Disparo Rápido por botón", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)
        ttk.Button(t_hdr, text="Apagar todo", command=self._turn_off_all_turbo).pack(side=tk.RIGHT)

        self._turbo_vars: Dict[int, Tuple[tk.StringVar, tk.IntVar]] = {}
        t_mode_labels = list(TURBO_MODES.values())
        t_grid = tk.Frame(turbo_card, bg=BG_CARD)
        t_grid.pack(fill=tk.BOTH, expand=True)
        for row_idx, code in enumerate(TURBO_BUTTON_CODES):
            spec = BUTTON_BY_CODE[code]
            tk.Label(t_grid, text=spec.short, width=4, bg=BG_ELEVATED, fg=CYAN, font=("Segoe UI", 8, "bold"), pady=2).grid(row=row_idx, column=0, padx=(0, 8), pady=2, sticky="w")
            m_var = tk.StringVar(value=TURBO_MODES[2])
            r_var = tk.IntVar(value=12)
            cb = ttk.Combobox(t_grid, textvariable=m_var, values=t_mode_labels, state="readonly", width=18)
            cb.grid(row=row_idx, column=1, padx=(0, 8), pady=2, sticky="ew")
            cb.bind("<<ComboboxSelected>>", lambda _e: self._mark_dirty())
            tk.Label(t_grid, text="Hz:", bg=BG_CARD, fg=TEXT_MUTED, font=("Segoe UI", 8)).grid(row=row_idx, column=2, padx=(0, 4))
            sp = tk.Spinbox(t_grid, from_=1, to=50, textvariable=r_var, width=4, bg=BG_INPUT, fg=TEXT_PRIMARY, buttonbackground=BG_ELEVATED, relief=tk.FLAT, command=self._mark_dirty)
            sp.grid(row=row_idx, column=3, pady=2)
            self._turbo_vars[code] = (m_var, r_var)
        t_grid.columnconfigure(1, weight=1)

        # Top Right: Live 6-Axis IMU Visualizer
        imu_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=10)
        imu_card.grid(row=0, column=1, sticky="nsew", padx=(5, 0), pady=(0, 8))
        tk.Label(imu_card, text="Sensor IMU de 6 Ejes (Acelerómetro y Giroscopio)", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(0, 8))
        self._imu_viz = ImuVisualizer(imu_card, width=360, height=136)
        self._imu_viz.pack(fill=tk.BOTH, expand=True, pady=(0, 6))
        self._mon_raw_lbl = tk.Label(imu_card, text="IMU 6-ejes: esperando telemetría D-Input...", bg=BG_INPUT, fg=TEXT_MUTED, padx=8, pady=4, font=("Consolas", 8))
        self._mon_raw_lbl.pack(fill=tk.X)

        # Bottom: USB Modes & Anti-Brick Guide
        usb_card = tk.Frame(tab, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
        usb_card.grid(row=1, column=0, columnspan=2, sticky="nsew")
        tk.Label(usb_card, text="Modos X-Input / D-Input, Reconexión Automática y Seguridad", bg=BG_CARD, fg=TEXT_PRIMARY, font=("Segoe UI", 10, "bold")).pack(anchor=tk.W, pady=(0, 6))

        info_text = (
            "• Cambio en caliente (Hot-Plug): Puedes alternar el mando entre X-Input y D-Input (Select + Start 2s o switch trasero)\n"
            "  con la aplicación abierta; Studio detecta el retorno a D-Input automáticamente y conserva tus cambios sin guardar.\n"
            "• Uso en juegos PC / X-Input: Configura botones, macros M1/M2, RGB o curvas en D-Input y pulsa 'Guardar en Flash (Permanente)'.\n"
            "  Al volver a X-Input (VID 045E / PID 028E), el firmware mantiene activos todos tus ajustes de Flash.\n"
            "• Protección Anti-Brick: Bloqueo estricto del comando OTA (0x53 0x11) en protocolo y capa Win32 HID."
        )
        tk.Label(usb_card, text=info_text, bg=BG_CARD, fg=TEXT_MUTED, justify=tk.LEFT, anchor="nw", font=("Segoe UI", 9)).pack(fill=tk.X, pady=(0, 8))
        self._diag_lbl = tk.Label(usb_card, text="USB: --", bg=BG_INPUT, fg=TEXT_MUTED, justify=tk.LEFT, anchor=tk.W, padx=10, pady=6, font=("Consolas", 8))
        self._diag_lbl.pack(fill=tk.X)

    # ---- Interactive Preview & State Sync ----

    def _on_preview_side_changed(self, view: str) -> None:
        self._preview.set_view(view)
        self._refresh_back_badges()

    def _on_preview_control_clicked(self, cid: str) -> None:
        self._m1_panel.set_highlight(cid == "M1")
        self._m2_panel.set_highlight(cid == "M2")
        for badge in self._remap_badges.values():
            badge.config(bg=BG_ELEVATED, fg=CYAN)

        if cid in ("M1", "M2"):
            self._nav_pills.select("buttons", notify=True)
            return

        btn_key = PREVIEW_TO_BUTTON_KEY.get(cid)
        if btn_key:
            self._nav_pills.select("buttons", notify=True)
            for spec in STANDARD_BUTTON_SPECS:
                if spec.key == btn_key or spec.short == btn_key:
                    self._highlighted_remap_code = spec.code
                    self._remap_badges[spec.code].config(bg=ACCENT, fg="#FFFFFF")
                    break

    def _on_back_panel_changed(self) -> None:
        self._refresh_back_badges()
        self._mark_dirty()

    def _refresh_back_badges(self) -> None:
        s1 = self._m1_panel.summary_short()
        s2 = self._m2_panel.summary_short()
        self._preview.set_back_badges(s1, s2)
        self._stage_m1_lbl.config(text=f"M1: {s1}")
        self._stage_m2_lbl.config(text=f"M2: {s2}")

    def _set_dirty_flags(self, ram: bool, flash: bool) -> None:
        self.dirty_ram = ram
        self.dirty_flash = flash
        self._has_unsaved_edits = bool(ram or flash)
        self._update_state_label()

    def _mark_dirty(self) -> None:
        if self._loading_ui:
            return
        self._set_dirty_flags(True, True)

    def _update_state_label(self) -> None:
        if self._busy_cmd:
            return
        if self.dirty_ram:
            self._state_lbl.config(text="● Cambios pendientes de aplicar al mando", fg=WARNING)
        elif self.dirty_flash:
            self._state_lbl.config(text="● Activo en RAM (pulsa Guardar en Flash para hacerlo permanente)", fg=CYAN)
        else:
            self._state_lbl.config(text="✔ Sincronizado con el mando", fg=SUCCESS)

    def _select_rgb_mode(self, mode_idx: int) -> None:
        self._rgb_mode_idx = clamp_int(mode_idx, 0, 3)
        self._refresh_rgb_mode_cards()
        self._on_rgb_widget_changed()

    def _refresh_rgb_mode_cards(self) -> None:
        for idx, (frame, tl, dl) in self._rgb_mode_cards.items():
            sel = idx == self._rgb_mode_idx
            frame.config(
                bg="#172A45" if sel else BG_ELEVATED,
                highlightbackground=CYAN if sel else BORDER,
                highlightthickness=2 if sel else 1,
            )
            tl.config(bg="#172A45" if sel else BG_ELEVATED, fg=CYAN if sel else TEXT_PRIMARY)
            dl.config(bg="#172A45" if sel else BG_ELEVATED, fg=TEXT_PRIMARY if sel else TEXT_MUTED)

    def _on_rgb_widget_changed(self) -> None:
        if self._loading_ui:
            return
        self._sync_rgb_preview()
        self._mark_dirty()
        if self._rgb_live_var.get() and self.session.connected:
            if self._rgb_preview_after_id:
                self.root.after_cancel(self._rgb_preview_after_id)
            self._rgb_preview_after_id = self.root.after(110, self._send_rgb_preview_ram)

    def _pick_preset_rgb(self, r: int, g: int, b: int) -> None:
        self._rgb_r, self._rgb_g, self._rgb_b = r, g, b
        if self._rgb_mode_idx >= 2:
            self._rgb_mode_idx = 0
            self._refresh_rgb_mode_cards()
        self._on_rgb_widget_changed()

    def _choose_custom_color(self) -> None:
        chosen = colorchooser.askcolor(
            color=f"#{self._rgb_r:02x}{self._rgb_g:02x}{self._rgb_b:02x}",
            title="Seleccionar color RGB",
            parent=self.root,
        )
        if chosen and chosen[0]:
            self._rgb_r, self._rgb_g, self._rgb_b = [clamp_int(round(c), 0, 255) for c in chosen[0]]
            if self._rgb_mode_idx >= 2:
                self._rgb_mode_idx = 0
                self._refresh_rgb_mode_cards()
            self._on_rgb_widget_changed()

    def _read_rgb_from_widgets(self) -> RgbConfig:
        return RgbConfig(
            enabled=self._rgb_enabled_var.get(),
            mode=self._rgb_mode_idx,
            brightness=clamp_int(self._rgb_bright_var.get(), 0, 100),
            speed=clamp_int(self._rgb_speed_var.get(), 0, 100),
            r=self._rgb_r,
            g=self._rgb_g,
            b=self._rgb_b,
            has_color=(self._rgb_mode_idx in (0, 1)),
        )

    def _sync_rgb_preview(self) -> None:
        cfg = self._read_rgb_from_widgets()
        self._preview.set_rgb_config(cfg)
        self._rgb_hex_lbl.config(text=f"#{cfg.r:02X}{cfg.g:02X}{cfg.b:02X} · R: {cfg.r}  G: {cfg.g}  B: {cfg.b}")
        mode_short = RGB_MODES.get(cfg.mode, "RGB").split(" ")[0]
        self._stage_rgb_lbl.config(
            text=f"RGB: {mode_short} {cfg.brightness}%" if cfg.enabled else "RGB: Apagado",
            fg=CYAN if cfg.enabled else TEXT_MUTED,
        )

    def _on_stick_changed(self, key: str, adjusted: str = "") -> None:
        if self._loading_ui:
            return
        w = self._stick_widgets[key]
        inner = w["inner"].get()
        outer = w["outer"].get()
        p1x, p2x = w["p1x"].get(), w["p2x"].get()

        self._loading_ui = True
        try:
            min_outer = max(inner + 10, 50)
            if outer < min_outer:
                outer = min_outer
                w["outer"].set(outer)
            if adjusted == "p1x" and p1x > p2x:
                p2x = clamp_int(p1x, 10, 95)
                p1x = min(p1x, p2x)
                w["p2x"].set(p2x)
                w["p1x"].set(p1x)
            elif adjusted == "p2x" and p2x < p1x:
                p1x = clamp_int(p2x, 5, 90)
                w["p1x"].set(p1x)
        finally:
            self._loading_ui = False

        w["graph"].render_curve(inner, outer, p1x, w["p1y"].get(), p2x, w["p2y"].get())
        self._mark_dirty()

    def _apply_stick_preset(self, key: str, inner: int, outer: int, p1x: int, p1y: int, p2x: int, p2y: int) -> None:
        w = self._stick_widgets[key]
        self._loading_ui = True
        try:
            w["inner"].set(inner)
            w["outer"].set(outer)
            w["p1x"].set(p1x)
            w["p1y"].set(p1y)
            w["p2x"].set(p2x)
            w["p2y"].set(p2y)
        finally:
            self._loading_ui = False
        self._on_stick_changed(key)

    def _set_trig_preset(self, key: str, mn: int, mx: int) -> None:
        v = self._trig_vars[key]
        v["min"].set(mn)
        v["max"].set(mx)
        v["p1x"].set(30)
        v["p1y"].set(30)
        v["p2x"].set(70)
        v["p2y"].set(70)
        self._mark_dirty()

    def _turn_off_all_turbo(self) -> None:
        for code, (m_var, _r) in self._turbo_vars.items():
            m_var.set(TURBO_MODES[2])
        self._mark_dirty()

    def _reset_remaps_1to1(self) -> None:
        self._loading_ui = True
        try:
            for spec in STANDARD_BUTTON_SPECS:
                self._remap_vars[spec.code].set(spec.label)
        finally:
            self._loading_ui = False
        self._mark_dirty()

    def _load_profile_to_ui(self, prof: ControllerProfile) -> None:
        self._loading_ui = True
        try:
            self.profile = prof
            self._m1_panel.load_from_profile(prof)
            self._m2_panel.load_from_profile(prof)

            for spec in STANDARD_BUTTON_SPECS:
                dst = prof.remaps.get(spec.code, spec.code)
                self._remap_vars[spec.code].set(btn_label(dst))

            self._rgb_enabled_var.set(prof.rgb.enabled)
            self._rgb_mode_idx = clamp_int(prof.rgb.mode, 0, 3)
            self._refresh_rgb_mode_cards()
            self._rgb_bright_var.set(prof.rgb.brightness)
            self._rgb_speed_var.set(prof.rgb.speed)
            self._rgb_r, self._rgb_g, self._rgb_b = prof.rgb.r, prof.rgb.g, prof.rgb.b
            self._sync_rgb_preview()

            for key, cfg in (("left_stick", prof.left_stick), ("right_stick", prof.right_stick)):
                w = self._stick_widgets[key]
                w["inner"].set(cfg.inner_deadzone)
                w["outer"].set(cfg.outer_limit)
                w["p1x"].set(cfg.p1_x)
                w["p1y"].set(cfg.p1_y)
                w["p2x"].set(cfg.p2_x)
                w["p2y"].set(cfg.p2_y)
                w["inv_x"].set(cfg.invert_x)
                w["inv_y"].set(cfg.invert_y)
                w["graph"].render_curve(cfg.inner_deadzone, cfg.outer_limit, cfg.p1_x, cfg.p1_y, cfg.p2_x, cfg.p2_y)

            for key, tcfg in (("left_trigger", prof.left_trigger), ("right_trigger", prof.right_trigger)):
                v = self._trig_vars[key]
                v["min"].set(tcfg.min_deadzone)
                v["max"].set(tcfg.max_limit)
                v["p1x"].set(tcfg.p1_x)
                v["p1y"].set(tcfg.p1_y)
                v["p2x"].set(tcfg.p2_x)
                v["p2y"].set(tcfg.p2_y)

            self._vib_left_var.set(prof.rumble.left)
            self._vib_right_var.set(prof.rumble.right)

            for code, (m_var, r_var) in self._turbo_vars.items():
                t = prof.turbos.get(code, TurboEntry(code))
                m_var.set(TURBO_MODES.get(t.mode, TURBO_MODES[2]))
                r_var.set(t.rate_hz)

            self._refresh_back_badges()
            self._set_dirty_flags(False, False)
        finally:
            self._loading_ui = False

    def _collect_profile_from_ui(self) -> ControllerProfile:
        prof = ControllerProfile()
        for spec in STANDARD_BUTTON_SPECS:
            lbl = self._remap_vars[spec.code].get()
            prof.remaps[spec.code] = next((c for c, t in self._remap_choices if t == lbl), spec.code)
        self._m1_panel.write_to_profile(prof)
        self._m2_panel.write_to_profile(prof)

        prof.rgb = self._read_rgb_from_widgets()

        def _var_int(var: tk.Variable, default: int) -> int:
            try:
                return int(var.get())
            except Exception:
                return default

        for key in ("left_stick", "right_stick"):
            w = self._stick_widgets[key]
            inner_dz = clamp_int(_var_int(w["inner"], 10), 0, 50)
            outer_lim = clamp_int(_var_int(w["outer"], 100), max(inner_dz + 10, 50), 100)
            p1x = clamp_int(_var_int(w["p1x"], 30), 5, 90)
            p2x = clamp_int(_var_int(w["p2x"], 70), max(10, p1x), 95)
            setattr(
                prof,
                key,
                StickConfig(
                    inner_deadzone=inner_dz,
                    outer_limit=outer_lim,
                    invert_x=bool(w["inv_x"].get()),
                    invert_y=bool(w["inv_y"].get()),
                    p1_x=p1x,
                    p1_y=clamp_int(_var_int(w["p1y"], 30), 0, 100),
                    p2_x=p2x,
                    p2_y=clamp_int(_var_int(w["p2y"], 70), 5, 100),
                ),
            )

        for key in ("left_trigger", "right_trigger"):
            v = self._trig_vars[key]
            min_dz = clamp_int(_var_int(v["min"], 8), 0, 80)
            max_lim = clamp_int(_var_int(v["max"], 95), max(min_dz + 5, 20), 100)
            p1x = clamp_int(_var_int(v["p1x"], 30), 0, 100)
            p2x = clamp_int(_var_int(v["p2x"], 70), p1x, 100)
            setattr(
                prof,
                key,
                TriggerConfig(
                    min_deadzone=min_dz,
                    max_limit=max_lim,
                    p1_x=p1x,
                    p1_y=clamp_int(_var_int(v["p1y"], 30), 0, 100),
                    p2_x=p2x,
                    p2_y=clamp_int(_var_int(v["p2y"], 70), 0, 100),
                ),
            )

        prof.rumble = RumbleConfig(
            left=clamp_int(_var_int(self._vib_left_var, 100), 0, 100),
            right=clamp_int(_var_int(self._vib_right_var, 100), 0, 100),
        )

        for code, (m_var, r_var) in self._turbo_vars.items():
            m_lbl = m_var.get()
            t_mode = next((k for k, val in TURBO_MODES.items() if val == m_lbl), 2)
            prof.turbos[code] = TurboEntry(
                button_code=code,
                mode=t_mode,
                rate_hz=clamp_int(_var_int(r_var, 12), 1, 50),
            )
        return prof

    # ---- Async Controller Operations & Hot-Plug Watcher ----

    def _post_ui(self, fn: Callable[[], None]) -> None:
        if not self._closing:
            self._ui_queue.put(fn)

    def _post_session_event(self, ev: SessionEvent) -> None:
        self._post_ui(lambda e=ev: self._on_session_event(e))

    def _run_bg(self, work: Callable[[], None]) -> None:
        threading.Thread(target=work, daemon=True).start()

    def _usb_watch_loop(self) -> None:
        """Detect X-Input -> D-Input return or cable plug-in automatically."""
        while not self._stop_watcher.is_set():
            self._stop_watcher.wait(0.75)
            if self._stop_watcher.is_set() or self._closing or self._busy_cmd:
                continue
            try:
                ev = self.session.poll_usb_watcher(self._has_unsaved_edits)
                if ev is not None:
                    self._post_session_event(ev)
            except Exception:
                pass

    def _apply_connected_chrome(self, pres: DevicePresence) -> None:
        diag = "\n".join(pres.usb_instances) if pres.usb_instances else "Ningún VID EasySMX D10 detectado"
        self._diag_lbl.config(text=f"Instancias USB ({pres.mode}):\n{diag}")
        self._banner.pack_forget()
        self._conn_badge.config(text="● D-Input Conectado (MI_02 OK)", bg="#0D2F24", fg=SUCCESS)
        if self.session.status:
            self._batt_lbl.config(text=f"Batería {self.session.status.battery_pct}%", fg=TEXT_PRIMARY)
        if self.session.info:
            self._sub_lbl.config(text=f"EasySMX D10 · {self.session.info.fw_label} · Interfaz MI_02 activa")
        self._set_action_buttons_enabled(True)

    def _apply_disconnected_chrome(self, pres: DevicePresence, err: Optional[str]) -> None:
        diag = "\n".join(pres.usb_instances) if pres.usb_instances else "Ningún VID EasySMX D10 detectado"
        self._diag_lbl.config(text=f"Instancias USB ({pres.mode}):\n{diag}")
        self._set_action_buttons_enabled(False)
        self._batt_lbl.config(text="Batería --", fg=TEXT_MUTED)
        self._preview.apply_telemetry(None)
        if pres.mode == "xinput":
            self._conn_badge.config(text="● Modo X-Input (esperando D-Input)", bg="#3A280A", fg=WARNING)
            self._banner_lbl.config(
                text="Mando detectado en modo X-Input (Xbox 360). En X-Input el firmware oculta el puerto de configuración.\n"
                "Tus cambios en pantalla se mantienen: pasa a D-Input (Select + Start 2s o switch trasero) y Studio reconectará solo."
            )
        else:
            msg = f"Conexión D-Input: {err}" if err else "Conecta tu EasySMX D10 por USB en modo D-Input para configurar (reconexión automática activa)."
            self._conn_badge.config(text="● Desconectado", bg="#2B1418", fg=DANGER)
            self._banner_lbl.config(text=msg)
        self._banner.pack(fill=tk.X, padx=12, pady=(0, 4), after=self._hdr)

    def _on_session_event(self, ev: SessionEvent) -> None:
        kind, pres, prof, err = ev
        if kind == "reconnected" and prof is not None:
            self._apply_connected_chrome(pres)
            self._load_profile_to_ui(prof)
            self._state_lbl.config(text="✔ D-Input reconectado automáticamente y perfil cargado", fg=SUCCESS)
        elif kind == "reconnected_keep_edits":
            self._apply_connected_chrome(pres)
            self._update_state_label()
        elif kind in ("lost", "presence_changed"):
            self._apply_disconnected_chrome(pres, err)

    def reconnect_async(self) -> None:
        self._conn_badge.config(text="● Conectando...", fg=CYAN)

        def job() -> None:
            pres, prof, err = self.session.scan_and_connect(read_profile=True)
            self._post_ui(lambda p=pres, pr=prof, e=err: self._on_connect_result(p, pr, e))

        self._run_bg(job)

    def _on_connect_result(self, pres: DevicePresence, prof: Optional[ControllerProfile], err: Optional[str]) -> None:
        if pres.mode == "dinput" and prof and not err:
            self._apply_connected_chrome(pres)
            self._load_profile_to_ui(prof)
        else:
            self._apply_disconnected_chrome(pres, err)

    def _set_action_buttons_enabled(self, enabled: bool) -> None:
        st = tk.NORMAL if (enabled and not self._busy_cmd) else tk.DISABLED
        self._btn_apply.config(state=st)
        self._btn_flash.config(state=st)

    def _send_rgb_preview_ram(self) -> None:
        cfg = self._read_rgb_from_widgets()

        def job() -> None:
            try:
                self.session.run_cmd(lambda c: c.apply_rgb(cfg))
                self._post_ui(lambda: self._on_preview_done(None))
            except Exception as exc:
                err_msg = str(exc)
                self._post_ui(lambda m=err_msg: self._on_preview_done(m))

        self._run_bg(job)

    def _on_preview_done(self, err: Optional[str]) -> None:
        if err:
            self._state_lbl.config(text=f"Vista previa pendiente (D-Input no disponible): {err}", fg=WARNING)

    def _apply_ram_async(self) -> None:
        if self._busy_cmd:
            return
        prof = self._collect_profile_from_ui()
        self._busy_cmd = True
        self._state_lbl.config(text="Aplicando perfil en RAM...", fg=CYAN)
        self._set_action_buttons_enabled(False)

        def job() -> None:
            try:
                self.session.run_cmd(lambda c: c.apply_full_profile_ram(prof))
                self._post_ui(lambda p=prof: self._on_apply_done(p, saved_flash=False, err=None))
            except Exception as exc:
                err_msg = str(exc)
                self._post_ui(lambda p=prof, m=err_msg: self._on_apply_done(p, saved_flash=False, err=m))

        self._run_bg(job)

    def _save_flash_async(self) -> None:
        if self._busy_cmd:
            return
        prof = self._collect_profile_from_ui()
        self._busy_cmd = True
        self._state_lbl.config(text="Aplicando y guardando en Flash del mando...", fg=CYAN)
        self._set_action_buttons_enabled(False)

        def job() -> None:
            try:
                def ops(c: D10Client) -> None:
                    c.apply_full_profile_ram(prof)
                    c.save_to_flash()
                self.session.run_cmd(ops)
                self._post_ui(lambda p=prof: self._on_apply_done(p, saved_flash=True, err=None))
            except Exception as exc:
                err_msg = str(exc)
                self._post_ui(lambda p=prof, m=err_msg: self._on_apply_done(p, saved_flash=True, err=m))

        self._run_bg(job)

    def _on_apply_done(self, prof: ControllerProfile, saved_flash: bool, err: Optional[str]) -> None:
        self._busy_cmd = False
        self._set_action_buttons_enabled(self.session.connected)
        if err:
            self._update_state_label()
            messagebox.showerror("Error de comunicación", f"No se pudo escribir al mando:\n{err}", parent=self.root)
            return
        self.profile = prof
        self._set_dirty_flags(False, not saved_flash)
        if saved_flash:
            self._state_lbl.config(text="✔ Guardado permanentemente en la Flash del mando", fg=SUCCESS)

    def _test_rumble_async(self) -> None:
        l_pct = clamp_int(self._vib_left_var.get(), 0, 100)
        r_pct = clamp_int(self._vib_right_var.get(), 0, 100)
        self._preview.flash_rumble(True)
        if self._rumble_flash_after_id:
            self.root.after_cancel(self._rumble_flash_after_id)
        self._rumble_flash_after_id = self.root.after(650, lambda: self._preview.flash_rumble(False))

        def job() -> None:
            try:
                self.session.run_cmd(lambda c: c.test_rumble(l_pct, r_pct, 0x03))
            except Exception as exc:
                err_msg = str(exc)
                self._post_ui(lambda m=err_msg: self._state_lbl.config(text=f"Error vibración: {m}", fg=DANGER))

        self._run_bg(job)

    def _confirm_factory_reset(self) -> None:
        ok = messagebox.askyesno(
            "Restablecer valores de fábrica",
            "¿Seguro que quieres restaurar los mapeos, RGB, zonas muertas y macros del mando a sus valores de fábrica?",
            icon="warning",
            parent=self.root,
        )
        if not ok:
            return
        self._busy_cmd = True
        self._state_lbl.config(text="Restableciendo valores de fábrica...", fg=WARNING)
        self._set_action_buttons_enabled(False)

        def job() -> None:
            try:
                def ops(c: D10Client) -> ControllerProfile:
                    c.factory_reset()
                    c.save_to_flash()
                    return c.read_profile()
                prof = self.session.run_cmd(ops)
                self._post_ui(lambda p=prof: self._on_factory_done(p, None))
            except Exception as exc:
                err_msg = str(exc)
                self._post_ui(lambda m=err_msg: self._on_factory_done(None, m))

        self._run_bg(job)

    def _on_factory_done(self, prof: Optional[ControllerProfile], err: Optional[str]) -> None:
        self._busy_cmd = False
        self._set_action_buttons_enabled(self.session.connected)
        if err:
            self._update_state_label()
            messagebox.showerror("Error", err, parent=self.root)
            return
        if prof is not None:
            self._load_profile_to_ui(prof)
            self._state_lbl.config(text="✔ Valores de fábrica restaurados", fg=SUCCESS)

    def _export_profile(self) -> None:
        prof = self._collect_profile_from_ui()
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Exportar perfil EasySMX D10",
            defaultextension=".json",
            filetypes=[("Perfil JSON", "*.json")],
            initialfile="easysmx_d10_perfil.json",
        )
        if path:
            Path(path).write_text(prof.to_json(), encoding="utf-8")
            self._state_lbl.config(text=f"Perfil exportado a {Path(path).name}", fg=SUCCESS)

    def _import_profile(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Importar perfil EasySMX D10",
            filetypes=[("Perfil JSON", "*.json")],
        )
        if not path:
            return
        try:
            prof = ControllerProfile.from_json(Path(path).read_text(encoding="utf-8"))
            self._load_profile_to_ui(prof)
            self._set_dirty_flags(True, True)
        except Exception as exc:
            messagebox.showerror("Archivo inválido", f"No se pudo leer el perfil JSON:\n{exc}", parent=self.root)

    # ---- Periodic UI / Animation / Telemetry Loops ----

    def _start_loops(self) -> None:
        self._tick_queue()
        self._tick_rgb_anim()
        self._tick_telemetry()
        threading.Thread(target=self._usb_watch_loop, daemon=True).start()

    def _tick_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        finally:
            if not self._closing:
                self.root.after(25, self._tick_queue)

    def _tick_rgb_anim(self) -> None:
        if not self._closing:
            self._preview.step_rgb_animation()
            self.root.after(42, self._tick_rgb_anim)

    def _tick_telemetry(self) -> None:
        if self._closing:
            return
        try:
            if self.session.connected:
                seq, sample = self.session.get_latest_telemetry(self._last_telem_seq)
                if sample is not None:
                    self._last_telem_seq = seq
                    self._render_telemetry(sample)
        finally:
            if not self._closing:
                self.root.after(16, self._tick_telemetry)

    def _render_telemetry(self, s: TelemetrySample) -> None:
        self._preview.apply_telemetry(s)
        self._stage_ls_lbl.config(text=f"LS ({s.lx:3d},{s.ly:3d})")
        self._stage_rs_lbl.config(text=f"RS ({s.rx:3d},{s.ry:3d})")
        self._stage_trig_lbl.config(text=f"LT:{s.lt:3d}  RT:{s.rt:3d}")

        lt_fill = 2.0 + (s.lt / 255.0) * 178.0
        rt_fill = 192.0 + (s.rt / 255.0) * 178.0
        self._trig_canvas.coords(self._stage_lt_bar, 2, 3, max(2.0, lt_fill), 12)
        self._trig_canvas.coords(self._stage_rt_bar, 192, 3, max(192.0, rt_fill), 12)

        for fld, mask, name, _ in TELEMETRY_BUTTON_BITS:
            pressed = (getattr(s, fld) & mask) != 0
            lbl = self._stage_btn_pills[name]
            lbl.config(bg=ACCENT if pressed else BG_ELEVATED, fg="#FFFFFF" if pressed else TEXT_MUTED)

        if self._active_tab_key == "advanced" and s.imu_raw:
            self._imu_viz.update_imu(s.imu_raw)
            imu_str = " ".join(f"{v:+6d}" for v in s.imu_raw)
            self._mon_raw_lbl.config(text=f"IMU 6-ejes: [{imu_str}]")

    def _on_close(self) -> None:
        self._closing = True
        self._stop_watcher.set()
        self.session.disconnect()
        self.root.destroy()


def run_app() -> int:
    root = tk.Tk()
    D10ConfiguratorApp(root)
    root.mainloop()
    return 0
