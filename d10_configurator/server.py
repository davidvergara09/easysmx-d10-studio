"""Local HTTP/1.1 Studio backend bridging Web UI and thread-safe ControllerSession."""

from __future__ import annotations

from dataclasses import asdict
import html
import json
import logging
import mimetypes
import os
import pathlib
import platform
import queue
import re
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import __version__
from .hid_win32 import DevicePresence, enumerate_hid_interfaces, parse_hid_path_ids
from .protocol import (
    BUTTON_BY_CODE,
    BackButtonMacro,
    ControllerProfile,
    D10Client,
    DINPUT_PID,
    DINPUT_VID,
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
    clamp_int,
)
from .recorder import (
    ButtonBinding,
    CALIBRATION_BUTTON_ORDER,
    CalibrationProfile,
    CalibrationStore,
    DPAD_CODES,
    MAX_RECORD_SECONDS,
    RECORDING_TIMING_NOTICE,
    active_buttons_for_sample,
    analyze_recording_quality,
    detect_button_binding,
    events_to_steps,
    extract_button_edges,
)
from .session import (
    STUDIO_LOGGER_NAME,
    ControllerSession,
    SessionEvent,
    close_studio_logging,
    configure_studio_logging,
    telemetry_clock,
)
from .library import ProfileLibrary
from .templates import TEMPLATES, TEMPLATES_BY_KEY
from .settings import SettingsStore
from .updates import RELEASES_URL, build_status, check_if_due, fetch_latest_version
from .verify import build_verification_report, plan_profile_writes

_logger = logging.getLogger(STUDIO_LOGGER_NAME)


def _sanitize_diag_text(text: str, extra_secrets: Tuple[str, ...] = ()) -> str:
    """Scrub tokens and user home/AppData paths before returning diagnostics."""
    out = text
    for sec in extra_secrets:
        if sec:
            out = out.replace(sec, "<REDACTED>")
    user_roots: List[str] = []
    for env_key in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            user_roots.append(val)
    try:
        user_roots.append(str(pathlib.Path.home()))
    except Exception:
        pass
    for root in sorted(set(user_roots), key=len, reverse=True):
        if len(root) > 3:
            out = re.sub(re.escape(root), "<USER_DIR>", out, flags=re.IGNORECASE)
    out = re.sub(r"[A-Za-z]:\\Users\\[^\\/\s\"']+", r"<USER_DIR>", out, flags=re.IGNORECASE)
    out = re.sub(r"/(?:home|Users)/[^/\s\"']+", r"<USER_DIR>", out)
    return out

_LOCAL_WEB_UI_DIR = pathlib.Path(__file__).resolve().parent / "web_ui"
_MEIPASS_DIR = getattr(sys, "_MEIPASS", None)
WEB_UI_DIR = (
    _LOCAL_WEB_UI_DIR
    if _LOCAL_WEB_UI_DIR.is_dir()
    else (
        pathlib.Path(_MEIPASS_DIR) / "d10_configurator" / "web_ui"
        if _MEIPASS_DIR
        else _LOCAL_WEB_UI_DIR
    )
)


def _profile_to_dict(prof: ControllerProfile) -> Dict[str, Any]:
    """Serialize ControllerProfile using numeric-code string keys/ints expected by Web UI."""
    return {
        "format": "easysmx_d10_web_v1",
        "remaps": {str(int(k)): int(v) for k, v in prof.remaps.items()},
        "macros": {
            str(int(k)): {
                "button_code": int(m.button_code),
                "trigger_mode": int(m.trigger_mode),
                "steps": [
                    {
                        "buttons": [int(c) for c in s.buttons],
                        "hold_ms": int(s.hold_ms),
                        "wait_ms": int(s.wait_ms),
                    }
                    for s in m.steps
                ],
            }
            for k, m in prof.macros.items()
        },
        "rgb": asdict(prof.rgb),
        "left_stick": asdict(prof.left_stick),
        "right_stick": asdict(prof.right_stick),
        "left_trigger": asdict(prof.left_trigger),
        "right_trigger": asdict(prof.right_trigger),
        "rumble": asdict(prof.rumble),
        "turbos": {
            str(int(k)): {"mode": int(t.mode), "rate_hz": int(t.rate_hz)}
            for k, t in prof.turbos.items()
        },
        "stick_swap_mode": int(prof.stick_swap_mode),
        "gyro_raw": [int(b) for b in prof.gyro_raw],
    }


def _safe_int_arg(value: Any, lo: int, hi: int, name: str) -> int:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Valor inválido para '{name}': {value!r}")
    return clamp_int(value, lo, hi)


def _profile_from_dict(data: Dict[str, Any]) -> ControllerProfile:
    if not isinstance(data, dict):
        raise ValueError("El perfil debe ser un objeto JSON")
    return ControllerProfile.from_json(json.dumps(data))


def _spec_catalog() -> Dict[str, Any]:
    return {
        "standard_buttons": [
            {"code": b.code, "key": b.key, "label": b.label, "short": b.short}
            for b in STANDARD_BUTTON_SPECS
        ],
        "rgb_modes": [{"id": k, "label": v} for k, v in RGB_MODES.items()],
        "rgb_presets": [
            {"name": name, "r": rgb[0], "g": rgb[1], "b": rgb[2]}
            for name, rgb in RGB_PRESETS
        ],
        "macro_trigger_modes": [{"id": k, "label": v} for k, v in MACRO_TRIGGER_MODES.items()],
        "turbo_modes": [{"id": k, "label": v} for k, v in TURBO_MODES.items()],
        "turbo_buttons": list(TURBO_BUTTON_CODES),
    }


class VerificationMismatchError(RuntimeError):
    """Raised before CMD_SAVE_FLASH when readback RAM profile diverges from expected."""

    def __init__(self, message: str, verification: Dict[str, Any]) -> None:
        super().__init__(message)
        self.verification = verification


class StudioStateManager:
    """Thread-safe state coordinator between HTTP requests, ControllerSession, and watcher."""

    def __init__(
        self,
        session: Optional[ControllerSession] = None,
        backups_dir: Optional[pathlib.Path] = None,
        logs_dir: Optional[pathlib.Path] = None,
        hid_scan_fn: Optional[Callable[..., List[Dict[str, Any]]]] = None,
        demo_mode: bool = False,
        update_fetch: Optional[Callable[[], str]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self.demo_mode = bool(demo_mode)
        self.log_path = configure_studio_logging(logs_dir=logs_dir)
        self._hid_scan_fn = hid_scan_fn or enumerate_hid_interfaces
        self.profile = ControllerProfile()
        self.dirty_ram = False
        self.dirty_flash = False
        self.last_error: Optional[str] = None
        self.last_verification: Optional[Dict[str, Any]] = None
        self.last_apply: Optional[Dict[str, Any]] = None
        self.event_seq = 0
        self.last_event_kind: str = "init"
        self.last_heartbeat = time.monotonic()
        self.client_seen = False
        self.stop_event = threading.Event()
        self.session = session or ControllerSession(
            on_connection_event=self._on_session_event,
            backups_dir=backups_dir,
        )
        self._cal_store = CalibrationStore(self.session.backup_manager.backups_dir)
        app_dir = self.session.backup_manager.backups_dir.parent
        self.library = ProfileLibrary(app_dir / "profiles")
        self.settings = SettingsStore(app_dir / "settings.json")
        self._update_fetch = update_fetch or (
            lambda: fetch_latest_version(user_agent=f"EasySMX-D10-Studio/{__version__}")
        )
        cached = self.settings.get("latest_release") or {}
        self.update_status: Dict[str, Any] = build_status(
            __version__,
            cached.get("version") if isinstance(cached, dict) else None,
            bool(self.settings.get("update_check")),
            float(self.settings.get("last_update_check") or 0.0),
        )
        self._cal_idle_samples: List[TelemetrySample] = []
        self._cal_bindings: Dict[int, ButtonBinding] = {}
        self._cal_skipped: List[int] = []
        self._cal_warnings: List[str] = []
        self._cal_seq_cursor: int = 0

        self._recording_active: bool = False
        self._recording_back_btn: int = 0x01
        self._recording_started_at: float = 0.0
        self._recording_last_seq: int = 0
        self._recording_cal: Optional[CalibrationProfile] = None
        self._recording_frames: List[Tuple[float, TelemetrySample]] = []
        self._last_recording_result: Optional[Dict[str, Any]] = None

        self._watcher_thread: Optional[threading.Thread] = None
        self._undo_profile: Optional[ControllerProfile] = None

    def start(self) -> None:
        # Initial hardware probe in background so UI loads instantaneously
        threading.Thread(target=self.reconnect, daemon=True).start()
        self._watcher_thread = threading.Thread(target=self._watch_loop, daemon=True)
        self._watcher_thread.start()
        if not self.demo_mode:
            threading.Thread(target=self.check_updates, daemon=True).start()

    def check_updates(self, force: bool = False) -> Dict[str, Any]:
        status = check_if_due(__version__, self.settings, fetch=self._update_fetch, force=force)
        if status.get("error"):
            _logger.info("Comprobación de actualizaciones fallida: %s", status["error"])
        with self._lock:
            self.event_seq += 1
            self.update_status = status
            return dict(status)

    def update_settings(self, changes: Dict[str, Any]) -> Dict[str, Any]:
        allowed = {k: changes[k] for k in ("update_check", "language", "ui_mode", "onboarding_done") if k in changes}
        public = self.settings.update(**allowed)
        with self._lock:
            self.update_status = dict(self.update_status, enabled=public["update_check"])
        if allowed.get("update_check") is True and not self.demo_mode:
            threading.Thread(target=self.check_updates, daemon=True).start()
        return {"settings": public, "update": self.update_status}

    def open_release_page(self) -> Dict[str, Any]:
        url = self.update_status.get("url") or f"{RELEASES_URL}/latest"
        if not str(url).startswith(RELEASES_URL + "/"):
            raise ValueError("URL de release inválida")
        import webbrowser

        webbrowser.open(url)
        return {"ok": True}

    def stop(self) -> None:
        self.stop_event.set()
        self.session.disconnect()
        close_studio_logging()

    def touch_heartbeat(self) -> None:
        self.last_heartbeat = time.monotonic()
        self.client_seen = True

    def _on_session_event(self, ev: SessionEvent) -> None:
        kind, _pres, prof, err = ev
        with self._lock:
            self.last_event_kind = kind
            self.event_seq += 1
            if kind == "reconnected" and prof is not None:
                self.profile = prof
                self.dirty_ram = False
                self.dirty_flash = False
                self.last_error = None
            elif kind in ("lost", "presence_changed"):
                self.last_error = err

    def _watch_loop(self) -> None:
        while not self.stop_event.is_set():
            self.stop_event.wait(0.75)
            if self.stop_event.is_set():
                break
            try:
                has_unsaved = self.dirty_ram or self.dirty_flash
                ev = self.session.poll_usb_watcher(has_unsaved)
                if ev is not None:
                    self._on_session_event(ev)
            except Exception:
                _logger.exception("Error inesperado en _watch_loop")

    def reconnect(self) -> Dict[str, Any]:
        pres, prof, err = self.session.scan_and_connect(read_profile=True)
        with self._lock:
            self.event_seq += 1
            self.last_event_kind = "reconnected" if prof is not None else "presence_changed"
            self.last_error = err
            if prof is not None:
                self.profile = prof
                self.dirty_ram = False
                self.dirty_flash = False
            return self.snapshot()

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            self._poll_recording_locked()
            pres = self.session.presence
            st = self.session.status
            inf = self.session.info
            return {
                "demo": self.demo_mode,
                "connected": self.session.connected,
                "mode": pres.mode,
                "usb_instances": list(pres.usb_instances),
                "status": {
                    "profile": st.profile,
                    "battery_pct": st.battery_pct,
                    "mode_flag": st.mode_flag,
                }
                if st
                else None,
                "info": {
                    "fw_label": inf.fw_label,
                    "version_bytes": list(inf.version_bytes),
                }
                if inf
                else None,
                "profile": _profile_to_dict(self.profile),
                "dirty_ram": self.dirty_ram,
                "dirty_flash": self.dirty_flash,
                "verification": self.last_verification,
                "last_apply": self.last_apply,
                "calibration": self.calibration_status(),
                "recording": self.recording_status(),
                "event_seq": self.event_seq,
                "last_event": self.last_event_kind,
                "error": self.last_error,
                "catalog": _spec_catalog(),
                "app_version": __version__,
                "settings": self.settings.public(),
                "update": self.update_status,
            }

    def update_draft(self, prof_dict: Dict[str, Any]) -> None:
        prof = _profile_from_dict(prof_dict)
        with self._lock:
            self.profile = prof
            self.dirty_ram = True
            self.dirty_flash = True

    def preview_rgb(self, rgb_dict: Dict[str, Any]) -> Dict[str, Any]:
        mode = _safe_int_arg(rgb_dict.get("mode", 2), 0, 3, "mode")
        cfg = RgbConfig(
            enabled=bool(rgb_dict.get("enabled", True)),
            mode=mode,
            brightness=_safe_int_arg(rgb_dict.get("brightness", 100), 0, 100, "brightness"),
            speed=_safe_int_arg(rgb_dict.get("speed", 50), 0, 100, "speed"),
            r=_safe_int_arg(rgb_dict.get("r", 0), 0, 255, "r"),
            g=_safe_int_arg(rgb_dict.get("g", 115), 0, 255, "g"),
            b=_safe_int_arg(rgb_dict.get("b", 255), 0, 255, "b"),
            has_color=mode in (0, 1),
        )
        self.session.run_cmd(lambda c: c.apply_rgb(cfg))
        with self._lock:
            self.profile.rgb = cfg
            self.dirty_ram = True
            self.dirty_flash = True
            return {"ok": True}

    def _verify_ram_against(self, expected: ControllerProfile) -> Dict[str, Any]:
        try:
            actual = self.session.run_cmd(lambda c: c.read_profile())
            return build_verification_report(expected, actual)
        except Exception as exc:
            _logger.warning("No se pudo releer el perfil tras escritura para verificación: %s", exc)
            return build_verification_report(expected, None, read_error=str(exc))

    def apply_ram(self, prof_dict: Dict[str, Any], full_write: bool = False) -> Dict[str, Any]:
        prof = _profile_from_dict(prof_dict)
        summary = self.session.apply_profile(prof, save_flash=False, full_write=full_write)
        ver = self._verify_ram_against(prof)
        with self._lock:
            self.profile = prof
            self.last_apply = summary
            self.last_verification = ver
            self.dirty_ram = ver.get("ok") is False
            self.dirty_flash = True
            self.last_error = None
            return self.snapshot()

    def _commit_flash_if_needed(self, prof: ControllerProfile) -> bool:
        """Commit RAM to Flash unless this connection already stored exactly `prof` there."""
        known = self.session.flash_profile
        if known is not None and plan_profile_writes(prof, known).empty:
            _logger.info("Flash ya contiene este perfil; se omite la escritura")
            return False
        self.session.commit_flash_only(prof)
        return True

    def save_flash(
        self, prof_dict: Dict[str, Any], force: bool = False, profile_id: Any = None
    ) -> Dict[str, Any]:
        prof = _profile_from_dict(prof_dict)
        summary = self.session.apply_profile(prof, save_flash=False)
        with self._lock:
            self.last_apply = summary
        ver = self._verify_ram_against(prof)
        if ver.get("ok") is False and not force:
            with self._lock:
                self.profile = prof
                self.last_verification = ver
                self.dirty_ram = True
                self.dirty_flash = True
            raise VerificationMismatchError(
                "La verificación en RAM detectó diferencias; no se guardó en Flash",
                ver,
            )

        flash_written = self._commit_flash_if_needed(prof)
        saved_profile = None
        if profile_id:
            saved_profile = self.library.update(profile_id, prof)
            self.settings.update(active_profile_id=saved_profile["id"])
        with self._lock:
            self.profile = prof
            self.last_verification = ver
            self.dirty_ram = False
            self.dirty_flash = False
            self.last_error = None
            snap = self.snapshot()
        snap["flash_written"] = flash_written
        snap["saved_profile"] = saved_profile
        return snap

    # ---- Calibration & Macro Recorder ----

    def _device_identity(self) -> Tuple[Optional[int], Optional[int], str]:
        pres = self.session.presence
        inf = self.session.info
        vid: Optional[int] = None
        pid: Optional[int] = None
        for inst in pres.usb_instances:
            v, p, _ = parse_hid_path_ids(inst)
            if v is not None and p is not None:
                vid, pid = v, p
                break
        if vid is None and pres.mi02_path:
            v, p, _ = parse_hid_path_ids(pres.mi02_path)
            if v is not None and p is not None:
                vid, pid = v, p
        fw_label = inf.fw_label if inf is not None else ""
        return vid, pid, fw_label

    def calibration_status(self) -> Dict[str, Any]:
        with self._lock:
            vid, pid, fw_label = self._device_identity()
            saved = self._cal_store.load()
            valid = False
            reason: Optional[str] = None
            active_bindings: Dict[int, ButtonBinding] = dict(self._cal_bindings)
            skipped = list(self._cal_skipped)
            warnings = list(self._cal_warnings)
            updated_at = ""
            if saved is not None:
                ok, mismatch_reason = saved.matches_device(vid, pid, fw_label)
                valid = ok
                reason = mismatch_reason
                updated_at = saved.updated_at
                if not active_bindings:
                    active_bindings = dict(saved.bindings)
                    skipped = list(saved.skipped_buttons)
                    warnings = list(saved.warnings)
            elif not active_bindings:
                reason = "Sin calibración guardada todavía."

            buttons_meta = []
            for code in CALIBRATION_BUTTON_ORDER:
                spec = BUTTON_BY_CODE[code]
                b = active_bindings.get(code)
                buttons_meta.append(
                    {
                        "code": code,
                        "key": spec.key,
                        "label": spec.label,
                        "short": spec.short,
                        "bound": b is not None,
                        "kind": b.kind if b is not None else None,
                        "skipped": code in skipped,
                    }
                )
            return {
                "valid": valid,
                "reason": reason,
                "calibrated_count": len(active_bindings),
                "total_count": len(CALIBRATION_BUTTON_ORDER),
                "buttons": buttons_meta,
                "skipped": [
                    BUTTON_BY_CODE[c].key if c in BUTTON_BY_CODE else hex(c)
                    for c in skipped
                ],
                "warnings": warnings,
                "updated_at": updated_at,
                "vid": f"0x{vid:04X}" if vid is not None else None,
                "pid": f"0x{pid:04X}" if pid is not None else None,
                "fw_label": fw_label,
            }

    def calibration_start(self, duration_ms: int = 350, **_ignored: Any) -> Dict[str, Any]:
        # Client-provided sample payloads are ignored; all samples come from session telemetry.
        _ = _ignored
        capture_s = clamp_int(duration_ms, 80, 4000) / 1000.0
        seq = self.session.get_telemetry_seq()
        deadline = time.monotonic() + capture_s
        collected: List[TelemetrySample] = []
        cur_seq = seq
        while time.monotonic() < deadline and len(collected) < 6:
            cur_seq, items = self.session.get_telemetry_since(cur_seq)
            for _, s in items:
                collected.append(s)
            if len(collected) >= 3:
                break
            time.sleep(0.025)
        if not collected:
            _, latest = self.session.get_latest_telemetry(-1)
            if latest is not None:
                collected = [latest]
        idle_samples = collected
        if not idle_samples:
            raise ValueError(
                "No se recibió telemetría en reposo del mando; comprueba que esté conectado en D-Input."
            )
        with self._lock:
            self._cal_idle_samples = idle_samples
            self._cal_bindings = {}
            self._cal_skipped = []
            self._cal_warnings = []
            self._cal_seq_cursor = cur_seq
        return {"ok": True, "idle_count": len(idle_samples), "calibration": self.calibration_status()}

    def calibration_capture(
        self,
        button_code: Any,
        *,
        skip: bool = False,
        duration_ms: int = 1500,
        **_ignored: Any,
    ) -> Dict[str, Any]:
        # Client-provided sample payloads are ignored; all samples come from session telemetry.
        _ = _ignored
        code = _safe_int_arg(button_code, 1, 255, "button_code")
        if skip:
            with self._lock:
                self._cal_bindings.pop(code, None)
                if code not in self._cal_skipped:
                    self._cal_skipped.append(code)
                if code in DPAD_CODES:
                    msg = f"Se omitió {btn_label(code)} en la calibración y no se grabará en macros."
                    if msg not in self._cal_warnings:
                        self._cal_warnings.append(msg)
                self._cal_seq_cursor = self.session.get_telemetry_seq()
            return {"ok": True, "skipped": True, "calibration": self.calibration_status()}

        with self._lock:
            idle_samples = list(self._cal_idle_samples)
            existing = dict(self._cal_bindings)
            step_cursor = self._cal_seq_cursor
        if not idle_samples:
            raise ValueError("Inicia primero la captura de estado en reposo.")

        start_seq = self.session.get_telemetry_seq()
        deadline = time.monotonic() + clamp_int(duration_ms, 150, 5000) / 1000.0
        active_samples: List[TelemetrySample] = []
        cur_seq = start_seq
        while time.monotonic() < deadline:
            cur_seq, items = self.session.get_telemetry_since(cur_seq)
            for _, s in items:
                active_samples.append(s)
            if len(active_samples) >= 4:
                has_change = any(
                    (s.buttons_byte4, s.buttons_byte5, s.buttons_byte6)
                    != (
                        idle_samples[0].buttons_byte4,
                        idle_samples[0].buttons_byte5,
                        idle_samples[0].buttons_byte6,
                    )
                    or s.lt > 128
                    or s.rt > 128
                    for s in active_samples
                )
                if has_change:
                    break
            time.sleep(0.025)
        if not active_samples:
            # Fallback to samples arrived since the previous calibration step finished,
            # never leaking telemetry from earlier buttons or before calibration began.
            cur_seq, recent = self.session.get_telemetry_since(step_cursor)
            active_samples = [s for _, s in recent]
        if not active_samples:
            _, latest = self.session.get_latest_telemetry(-1)
            if latest is not None:
                active_samples = [latest]

        binding, err = detect_button_binding(code, idle_samples, active_samples, existing)
        with self._lock:
            self._cal_seq_cursor = max(self._cal_seq_cursor, cur_seq)
        if binding is None:
            raise ValueError(err or "No se pudo calibrar este botón.")

        with self._lock:
            self._cal_bindings = existing
            self._cal_bindings[code] = binding
            if code in self._cal_skipped:
                self._cal_skipped.remove(code)
        return {
            "ok": True,
            "button_code": code,
            "binding": binding.to_dict(),
            "calibration": self.calibration_status(),
        }

    def calibration_finish(self) -> Dict[str, Any]:
        with self._lock:
            vid, pid, fw_label = self._device_identity()
            if not self._cal_bindings:
                raise ValueError("Calibra al menos un botón antes de guardar.")
            cal = CalibrationProfile(
                vid=vid,
                pid=pid,
                fw_label=fw_label,
                bindings=dict(self._cal_bindings),
                skipped_buttons=list(self._cal_skipped),
                warnings=list(self._cal_warnings),
            )
            self._cal_store.save(cal)
        return self.snapshot()

    def calibration_reset(self) -> Dict[str, Any]:
        with self._lock:
            self._cal_idle_samples = []
            self._cal_bindings = {}
            self._cal_skipped = []
            self._cal_warnings = []
            self._cal_store.clear()
        return self.snapshot()

    def _finalize_recording_locked(self, auto_stopped: bool = False) -> Dict[str, Any]:
        cal = self._recording_cal
        frames = list(self._recording_frames)
        back_btn = self._recording_back_btn
        self._recording_active = False
        self._recording_cal = None
        self._recording_frames = []
        quality = analyze_recording_quality(frames)
        if cal is None:
            res = {
                "steps": [],
                "truncated": False,
                "warning": "Calibración no disponible.",
                "event_count": 0,
                "sample_count": quality["sample_count"],
                "sample_rate_hz": quality["sample_rate_hz"],
                "max_gap_ms": quality["max_gap_ms"],
                "gap_count": quality["gap_count"],
                "quality": quality,
            }
        else:
            events = extract_button_edges(frames, cal)
            conv = events_to_steps(events)
            warn_parts: List[str] = []
            if auto_stopped:
                warn_parts.append(
                    f"Grabación detenida automáticamente al alcanzar {int(MAX_RECORD_SECONDS)} s."
                )
            if conv.warning:
                warn_parts.append(conv.warning)
            if quality["warning"]:
                warn_parts.append(str(quality["warning"]))
            warn = " ".join(warn_parts) if warn_parts else None
            res = {
                "ok": True,
                "back_btn": back_btn,
                "steps": [
                    {
                        "buttons": [int(b) for b in st.buttons],
                        "hold_ms": int(st.hold_ms),
                        "wait_ms": int(st.wait_ms),
                    }
                    for st in conv.steps
                ],
                "truncated": conv.truncated,
                "warning": warn,
                "quality_warning": quality["warning"],
                "event_count": conv.event_count,
                "sample_count": quality["sample_count"],
                "sample_rate_hz": quality["sample_rate_hz"],
                "max_gap_ms": quality["max_gap_ms"],
                "gap_count": quality["gap_count"],
                "quality": quality,
                "auto_stopped": auto_stopped,
                "notice": RECORDING_TIMING_NOTICE,
                "calibration_warnings": list(cal.warnings),
            }
        self._last_recording_result = res
        return res

    def _poll_recording_locked(self) -> Optional[Dict[str, Any]]:
        if not self._recording_active:
            return None
        new_seq, items = self.session.get_telemetry_since(self._recording_last_seq)
        self._recording_last_seq = new_seq
        cutoff = self._recording_started_at + MAX_RECORD_SECONDS
        for ts, sample in items:
            if ts <= cutoff:
                self._recording_frames.append((ts, sample))
        if telemetry_clock() >= cutoff:
            return self._finalize_recording_locked(auto_stopped=True)
        return None

    def recording_status(self) -> Dict[str, Any]:
        with self._lock:
            self._poll_recording_locked()
            elapsed = (
                max(0.0, telemetry_clock() - self._recording_started_at)
                if self._recording_active
                else 0.0
            )
            return {
                "active": self._recording_active,
                "back_btn": self._recording_back_btn,
                "elapsed_s": round(elapsed, 2),
                "max_seconds": MAX_RECORD_SECONDS,
                "notice": RECORDING_TIMING_NOTICE,
                "last_result": self._last_recording_result,
            }

    def start_macro_recording(self, back_btn: Any) -> Dict[str, Any]:
        code = _safe_int_arg(back_btn, 1, 2, "back_btn")
        cal = self._cal_store.load()
        vid, pid, fw_label = self._device_identity()
        if cal is None:
            raise ValueError("Calibra los botones antes de grabar un macro.")
        ok, reason = cal.matches_device(vid, pid, fw_label)
        if not ok:
            raise ValueError(reason or "Calibración inválida para este mando.")
        with self._lock:
            self._recording_active = True
            self._recording_back_btn = code
            self._recording_started_at = telemetry_clock()
            self._recording_last_seq = self.session.get_telemetry_seq()
            self._recording_cal = cal
            self._recording_frames = []
            self._last_recording_result = None
            return self.recording_status()

    def stop_macro_recording(self) -> Dict[str, Any]:
        with self._lock:
            if not self._recording_active:
                if self._last_recording_result is not None:
                    res = dict(self._last_recording_result)
                    res["recording"] = self.recording_status()
                    return res
                raise ValueError("No hay ninguna grabación de macro activa.")
            self._poll_recording_locked()
            if self._recording_active:
                res = self._finalize_recording_locked(auto_stopped=False)
            else:
                res = dict(self._last_recording_result or {})
            res["recording"] = self.recording_status()
            return res

    def list_backups(self) -> Dict[str, Any]:
        return {"backups": self.session.backup_manager.list_backups()}

    def restore_backup(self, name: Any) -> Dict[str, Any]:
        prof = self.session.backup_manager.load_backup(name)
        with self._lock:
            self.profile = prof
            self.dirty_ram = True
            self.dirty_flash = True
            self.last_error = None
            return self.snapshot()

    def _seed_templates_once(self) -> None:
        if self.settings.get("templates_seeded"):
            return
        if self.library.is_empty():
            for tpl in TEMPLATES:
                try:
                    self.library.save(tpl.name, tpl.build(), icon=tpl.icon)
                except ValueError:
                    pass
        self.settings.update(templates_seeded=True)

    def detect_active_profile(self) -> Optional[str]:
        """Library profile whose settings match what the controller has (None = custom)."""
        device = self.session.last_device_profile
        if device is None:
            return None
        items = self.library.list()
        hint = self.settings.get("active_profile_id")
        items.sort(key=lambda it: 0 if it["id"] == hint else 1)
        for item in items:
            try:
                if plan_profile_writes(self.library.load(item["id"]), device).empty:
                    return item["id"]
            except (OSError, ValueError):
                continue
        return None

    def list_profiles(self) -> Dict[str, Any]:
        self._seed_templates_once()
        return {
            "profiles": self.library.list(),
            "active_id": self.detect_active_profile() if self.session.connected else None,
            "connected": self.session.connected,
            "can_undo": self._undo_profile is not None,
        }

    def list_templates(self) -> Dict[str, Any]:
        return {
            "templates": [
                {
                    "key": tpl.key,
                    "name": tpl.name,
                    "icon": tpl.icon,
                    "description": tpl.description,
                    "profile": _profile_to_dict(tpl.build()),
                }
                for tpl in TEMPLATES
            ]
        }

    def get_named_profile(self, profile_id: Any) -> Dict[str, Any]:
        info = self.library.get(profile_id)
        info["profile"] = _profile_to_dict(info["profile"])
        return info

    def rename_named_profile(self, profile_id: Any, name: Any, icon: Any = None) -> Dict[str, Any]:
        renamed = self.library.rename(profile_id, name, icon)
        if self.settings.get("active_profile_id") == profile_id:
            self.settings.update(active_profile_id=renamed["id"])
        return {"renamed": renamed, **self.list_profiles()}

    def duplicate_named_profile(self, profile_id: Any, suffix: Any = None) -> Dict[str, Any]:
        label = suffix.strip() if isinstance(suffix, str) and 0 < len(suffix.strip()) <= 20 else "copia"
        copy = self.library.duplicate(profile_id, copy_suffix=label)
        return {"created": copy, **self.list_profiles()}

    def create_profile_shortcut(self, profile_id: Any) -> Dict[str, Any]:
        """Desktop shortcut that activates this profile without opening the window."""
        if self.demo_mode:
            raise ValueError("Los accesos directos no están disponibles en modo demo.")
        from .quickapply import build_shortcut_spec, create_shortcut

        info = self.library.get(profile_id)
        path = create_shortcut(build_shortcut_spec(info["id"], info["name"]))
        return {"ok": True, "path": _sanitize_diag_text(str(path)), "file": path.name}

    def activate_profile(self, profile_id: Any) -> Dict[str, Any]:
        """One click: write the profile to RAM, verify the readback, then store it in Flash."""
        info = self.library.get(profile_id)
        result = self._write_profile_to_controller(info["profile"])
        self.settings.update(active_profile_id=profile_id)
        result["activated"] = {"id": profile_id, "name": info["name"], "icon": info["icon"]}
        return result

    def undo_activation(self) -> Dict[str, Any]:
        prev = self._undo_profile
        if prev is None:
            raise ValueError("No hay ningún cambio que deshacer.")
        result = self._write_profile_to_controller(prev, remember_undo=False)
        self._undo_profile = None
        self.settings.update(active_profile_id=self.detect_active_profile())
        result["undone"] = True
        return result

    def _write_profile_to_controller(
        self, prof: ControllerProfile, remember_undo: bool = True
    ) -> Dict[str, Any]:
        summary = self.session.apply_profile(prof, save_flash=False)
        before = self.session.last_pre_apply_profile
        ver = self._verify_ram_against(prof)
        if ver.get("ok") is False:
            with self._lock:
                self.last_verification = ver
            raise VerificationMismatchError(
                "El mando no confirmó todos los ajustes; no se guardó. Inténtalo de nuevo.", ver
            )
        flash_written = self._commit_flash_if_needed(prof)
        if remember_undo and before is not None and not plan_profile_writes(prof, before).empty:
            self._undo_profile = before
        with self._lock:
            self.profile = prof
            self.last_apply = summary
            self.last_verification = ver
            self.dirty_ram = False
            self.dirty_flash = False
            self.last_error = None
            snap = self.snapshot()
        snap["flash_written"] = flash_written
        snap["profiles_state"] = self.list_profiles()
        return snap

    def save_named_profile(self, name: Any, prof_dict: Any, icon: Any = None) -> Dict[str, Any]:
        if not isinstance(prof_dict, dict):
            raise ValueError("Campo 'profile' inválido o ausente")
        saved = self.library.save(name, _profile_from_dict(prof_dict), icon=icon)
        return {"saved": saved, **self.list_profiles()}

    def load_named_profile(self, profile_id: Any) -> Dict[str, Any]:
        prof = self.library.load(profile_id)
        with self._lock:
            self.profile = prof
            self.dirty_ram = True
            self.dirty_flash = True
            self.last_error = None
            return self.snapshot()

    def delete_named_profile(self, profile_id: Any) -> Dict[str, Any]:
        self.library.delete(profile_id)
        if self.settings.get("active_profile_id") == profile_id:
            self.settings.update(active_profile_id=None)
        return self.list_profiles()

    def diagnostics(self, auth_token: str = "") -> Dict[str, Any]:
        secrets_to_scrub = (auth_token,) if auth_token else ()
        with self._lock:
            pres = self.session.presence
            inf = self.session.info
            err = (
                _sanitize_diag_text(self.last_error, secrets_to_scrub)
                if self.last_error
                else None
            )
            log_tail: List[str] = []
            try:
                if self.log_path.is_file():
                    lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
                    log_tail = [_sanitize_diag_text(line, secrets_to_scrub) for line in lines]
            except OSError as exc:
                log_tail = [f"Error leyendo log: {_sanitize_diag_text(str(exc), secrets_to_scrub)}"]
            return {
                "app_version": __version__,
                "python_version": platform.python_version(),
                "platform": sys.platform,
                "mode": pres.mode,
                "usb_instances": [
                    _sanitize_diag_text(inst, secrets_to_scrub) for inst in pres.usb_instances
                ],
                "firmware_info": (
                    {"fw_label": inf.fw_label, "version_bytes": list(inf.version_bytes)}
                    if inf
                    else None
                ),
                "last_error": err,
                "log_tail": log_tail,
            }

    def hid_scan(
        self, include_all: bool = False, extra_vid: Optional[int] = None
    ) -> Dict[str, Any]:
        """Execute read-only HID enumeration (zero device writes)."""
        interfaces = self._hid_scan_fn(vid_filter=extra_vid, include_all=include_all)
        return {
            "include_all": bool(include_all),
            "extra_vid": f"0x{extra_vid:04X}" if extra_vid is not None else None,
            "count": len(interfaces),
            "interfaces": interfaces,
        }

    def test_rumble(self, left_pct: int, right_pct: int) -> Dict[str, Any]:
        lp = _safe_int_arg(left_pct, 0, 100, "left")
        rp = _safe_int_arg(right_pct, 0, 100, "right")
        self.session.run_cmd(lambda c: c.test_rumble(lp, rp, 0x03))
        return {"ok": True}

    def factory_reset(self) -> Dict[str, Any]:
        def ops(c: D10Client) -> ControllerProfile:
            c.factory_reset()
            c.save_to_flash()
            return c.read_profile()

        prof = self.session.run_cmd(ops)
        self.session.last_device_profile = ControllerProfile.from_json(prof.to_json())
        self.session.flash_profile = ControllerProfile.from_json(prof.to_json())
        self.settings.update(active_profile_id=None)
        with self._lock:
            self.profile = prof
            self.dirty_ram = False
            self.dirty_flash = False
            self.last_verification = build_verification_report(prof, prof)
            self.last_error = None
            return self.snapshot()

    def telemetry_packet(self, after_seq: int) -> Dict[str, Any]:
        self.touch_heartbeat()
        rec_state = self.recording_status()
        seq, sample = self.session.get_latest_telemetry(after_seq)
        pres = self.session.presence
        st = self.session.status
        res: Dict[str, Any] = {
            "seq": seq,
            "connected": self.session.connected,
            "mode": pres.mode,
            "event_seq": self.event_seq,
            "battery_pct": st.battery_pct if st else None,
            "recording": rec_state,
        }
        if sample is not None:
            res["sample"] = {
                "b4": sample.buttons_byte4,
                "b5": sample.buttons_byte5,
                "b6": sample.buttons_byte6,
                "lx": sample.lx,
                "ly": sample.ly,
                "rx": sample.rx,
                "ry": sample.ry,
                "lt": sample.lt,
                "rt": sample.rt,
                "imu": list(sample.imu_raw),
            }
        return res


class StudioHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, state: StudioStateManager, auth_token: str) -> None:
        self.state = state
        self.auth_token = auth_token
        self.bye_at: Optional[float] = None
        super().__init__(("127.0.0.1", 0), _StudioHandler)


MAX_JSON_BODY = 2 * 1024 * 1024
STREAM_INTERVAL_S = 1.0 / 60.0
STREAM_KEEPALIVE_S = 0.25

_CSP_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; "
    "base-uri 'self'; frame-ancestors 'none'"
)


class _StudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: StudioHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_security_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", _CSP_POLICY)

    def _validate_host(self) -> bool:
        expected = f"127.0.0.1:{self.server.server_address[1]}"
        host = (self.headers.get("Host") or "").strip()
        return bool(host) and secrets.compare_digest(host, expected)

    def _validate_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        expected = f"http://127.0.0.1:{self.server.server_address[1]}"
        return secrets.compare_digest(origin.strip(), expected)

    def _is_token_valid(self, candidate: Any) -> bool:
        if not isinstance(candidate, str) or not candidate:
            return False
        return secrets.compare_digest(candidate, self.server.auth_token)

    def _has_json_content_type(self) -> bool:
        raw_ct = self.headers.get("Content-Type") or ""
        mime = raw_ct.split(";", 1)[0].strip().lower()
        return mime == "application/json"

    def _send_json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _send_index_html(self) -> None:
        index_path = WEB_UI_DIR / "index.html"
        if not index_path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Archivo no encontrado"})
            return
        text = index_path.read_text(encoding="utf-8")
        token_meta = f'<meta name="studio-token" content="{html.escape(self.server.auth_token, quote=True)}" />'
        if '<meta name="studio-token" content="" />' in text:
            text = text.replace('<meta name="studio-token" content="" />', token_meta, 1)
        elif "</head>" in text:
            text = text.replace("</head>", f"  {token_meta}\n</head>", 1)
        data = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: pathlib.Path) -> None:
        if not path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Archivo no encontrado"})
            return
        data = path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(path))
        if path.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif path.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif path.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        else:
            ctype = ctype or "application/octet-stream"
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(data)

    def _stream_telemetry(self) -> None:
        """Server-Sent Events push of telemetry/connection packets (~60 Hz).

        Replaces 60 req/s HTTP polling: a single long-lived response that browsers do not
        throttle in hidden/minimized windows the way they throttle timers. While the stream
        is open it also keeps the desktop heartbeat fresh; a failed write ends the stream.
        """
        state = self.server.state
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self._send_security_headers()
        self.end_headers()
        self.close_connection = True
        self.server.bye_at = None
        last_seq = -1
        last_sent = 0.0
        try:
            self.wfile.write(b"retry: 1000\n\n")
            self.wfile.flush()
            while not state.stop_event.is_set():
                pkt = state.telemetry_packet(last_seq)
                last_seq = int(pkt.get("seq", last_seq))
                now = time.monotonic()
                if "sample" in pkt or (now - last_sent) >= STREAM_KEEPALIVE_S:
                    data = json.dumps(pkt, ensure_ascii=False, separators=(",", ":"))
                    self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    last_sent = now
                state.stop_event.wait(STREAM_INTERVAL_S)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def _read_json(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0") or "0"
        length = int(raw_len)
        if length < 0 or length > MAX_JSON_BODY:
            raise ValueError("Tamaño de petición JSON inválido")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Se esperaba un objeto JSON")
        return data

    def do_GET(self) -> None:
        if not self._validate_host():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Host no autorizado"})
            return

        parsed = urlparse(self.path)
        rel = parsed.path

        if rel == "/" or rel == "/index.html":
            self.server.bye_at = None
            self.server.state.touch_heartbeat()
            self._send_index_html()
            return

        if rel.startswith("/assets/"):
            name = pathlib.Path(rel[len("/assets/") :]).name
            self._send_file(WEB_UI_DIR / name)
            return

        if rel == "/api/stream":
            # EventSource cannot send custom headers, so the token may come in the query string.
            if not self._validate_origin():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Origen no autorizado"})
                return
            qs_token = (parse_qs(parsed.query).get("token") or [""])[0]
            if not (
                self._is_token_valid(self.headers.get("X-Studio-Token"))
                or self._is_token_valid(qs_token)
            ):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Token de sesión inválido o ausente"})
                return
            self._stream_telemetry()
            return

        if rel.startswith("/api/"):
            if not self._validate_origin():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Origen no autorizado"})
                return
            if not self._is_token_valid(self.headers.get("X-Studio-Token")):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Token de sesión inválido o ausente"})
                return

            if rel == "/api/state":
                self.server.bye_at = None
                self.server.state.touch_heartbeat()
                self._send_json(HTTPStatus.OK, self.server.state.snapshot())
                return

            if rel == "/api/telemetry":
                qs = parse_qs(parsed.query)
                try:
                    after = int(qs.get("after", ["-1"])[0])
                except (TypeError, ValueError):
                    after = -1
                self.server.bye_at = None
                self._send_json(HTTPStatus.OK, self.server.state.telemetry_packet(after))
                return

            if rel == "/api/profiles":
                self._send_json(HTTPStatus.OK, self.server.state.list_profiles())
                return

            if rel == "/api/profiles/templates":
                self._send_json(HTTPStatus.OK, self.server.state.list_templates())
                return

            if rel == "/api/profiles/get":
                pid = (parse_qs(parsed.query).get("id") or [""])[0]
                self._send_json(HTTPStatus.OK, self.server.state.get_named_profile(pid))
                return

            if rel == "/api/backups":
                self._send_json(HTTPStatus.OK, self.server.state.list_backups())
                return

            if rel == "/api/diagnostics":
                self._send_json(
                    HTTPStatus.OK, self.server.state.diagnostics(self.server.auth_token)
                )
                return

            if rel == "/api/calibration":
                self._send_json(HTTPStatus.OK, self.server.state.calibration_status())
                return

            if rel == "/api/macro_record/status":
                self._send_json(HTTPStatus.OK, self.server.state.recording_status())
                return

            if rel == "/api/hid_scan":
                qs = parse_qs(parsed.query)
                include_all = qs.get("all", ["0"])[0].strip().lower() in ("1", "true", "yes")
                raw_vid = (qs.get("vid", [""])[0] or "").strip()
                extra_vid: Optional[int] = None
                if raw_vid:
                    try:
                        extra_vid = int(raw_vid, 16) & 0xFFFF
                    except ValueError:
                        self._send_json(
                            HTTPStatus.BAD_REQUEST, {"error": "Parámetro 'vid' inválido (usa hex, ej. 0x11C0)"}
                        )
                        return
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.hid_scan(include_all=include_all, extra_vid=extra_vid),
                )
                return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Ruta desconocida"})

    def _reject(self, code: int, message: str) -> None:
        """Answer an early rejection after draining the request body.

        Closing a socket with unread request bytes makes Windows send a TCP RST, so the
        client could see "connection reset" instead of the actual 4xx response.
        """
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if 0 < length <= MAX_JSON_BODY:
            try:
                self.rfile.read(length)
            except OSError:
                pass
        else:
            self.close_connection = True
        self._send_json(code, {"error": message})

    def do_POST(self) -> None:
        if not self._validate_host():
            self._reject(HTTPStatus.FORBIDDEN, "Host no autorizado")
            return

        parsed = urlparse(self.path)
        rel = parsed.path
        if rel.startswith("/api/"):
            if not self._validate_origin():
                self._reject(HTTPStatus.FORBIDDEN, "Origen no autorizado")
                return
            if rel != "/api/bye" and not self._is_token_valid(self.headers.get("X-Studio-Token")):
                self._reject(HTTPStatus.FORBIDDEN, "Token de sesión inválido o ausente")
                return

        if not self._has_json_content_type():
            self._reject(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type debe ser application/json")
            return

        try:
            body = self._read_json()
            if rel == "/api/bye":
                if not (
                    self._is_token_valid(self.headers.get("X-Studio-Token"))
                    or self._is_token_valid(body.get("token"))
                ):
                    self._send_json(
                        HTTPStatus.FORBIDDEN, {"error": "Token de sesión inválido o ausente"}
                    )
                    return
                self.server.bye_at = time.monotonic()
                self._send_json(HTTPStatus.OK, {"ok": True})
            elif rel == "/api/reconnect":
                self._send_json(HTTPStatus.OK, self.server.state.reconnect())
            elif rel == "/api/draft":
                prof_obj = body.get("profile")
                if not isinstance(prof_obj, dict):
                    raise ValueError("Campo 'profile' inválido o ausente")
                self.server.state.update_draft(prof_obj)
                self._send_json(HTTPStatus.OK, {"ok": True})
            elif rel == "/api/preview_rgb":
                self._send_json(HTTPStatus.OK, self.server.state.preview_rgb(body))
            elif rel == "/api/apply_ram":
                prof_obj = body.get("profile")
                if not isinstance(prof_obj, dict):
                    raise ValueError("Campo 'profile' inválido o ausente")
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.apply_ram(prof_obj, full_write=bool(body.get("full", False))),
                )
            elif rel == "/api/save_flash":
                prof_obj = body.get("profile")
                if not isinstance(prof_obj, dict):
                    raise ValueError("Campo 'profile' inválido o ausente")
                force_flag = bool(body.get("force", False))
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.save_flash(
                        prof_obj, force=force_flag, profile_id=body.get("profile_id") or None
                    ),
                )
            elif rel == "/api/calibration/start":
                raw_dur = body.get("duration_ms", 350)
                if isinstance(raw_dur, bool) or raw_dur is None:
                    raw_dur = 350
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.calibration_start(duration_ms=int(raw_dur)),
                )
            elif rel == "/api/calibration/capture":
                raw_dur = body.get("duration_ms", body.get("timeout_ms", 1500))
                if isinstance(raw_dur, bool) or raw_dur is None:
                    raw_dur = 1500
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.calibration_capture(
                        body.get("button_code"),
                        skip=bool(body.get("skip", False)),
                        duration_ms=int(raw_dur),
                    ),
                )
            elif rel == "/api/calibration/finish":
                self._send_json(HTTPStatus.OK, self.server.state.calibration_finish())
            elif rel == "/api/calibration/reset":
                self._send_json(HTTPStatus.OK, self.server.state.calibration_reset())
            elif rel == "/api/macro_record/start":
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.start_macro_recording(body.get("back_btn")),
                )
            elif rel == "/api/macro_record/stop":
                self._send_json(HTTPStatus.OK, self.server.state.stop_macro_recording())
            elif rel == "/api/test_rumble":
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.test_rumble(body.get("left", 100), body.get("right", 100)),
                )
            elif rel == "/api/factory_reset":
                self._send_json(HTTPStatus.OK, self.server.state.factory_reset())
            elif rel == "/api/validate_import":
                prof = _profile_from_dict(body)
                self._send_json(HTTPStatus.OK, {"profile": _profile_to_dict(prof)})
            elif rel == "/api/settings":
                self._send_json(HTTPStatus.OK, self.server.state.update_settings(body))
            elif rel == "/api/update_check":
                self._send_json(HTTPStatus.OK, {"update": self.server.state.check_updates(force=True)})
            elif rel == "/api/open_release":
                self._send_json(HTTPStatus.OK, self.server.state.open_release_page())
            elif rel == "/api/profiles/save":
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.save_named_profile(body.get("name"), body.get("profile"), body.get("icon")),
                )
            elif rel == "/api/profiles/activate":
                self._send_json(HTTPStatus.OK, self.server.state.activate_profile(body.get("id")))
            elif rel == "/api/profiles/shortcut":
                self._send_json(HTTPStatus.OK, self.server.state.create_profile_shortcut(body.get("id")))
            elif rel == "/api/profiles/undo":
                self._send_json(HTTPStatus.OK, self.server.state.undo_activation())
            elif rel == "/api/profiles/rename":
                self._send_json(
                    HTTPStatus.OK,
                    self.server.state.rename_named_profile(body.get("id"), body.get("name"), body.get("icon")),
                )
            elif rel == "/api/profiles/duplicate":
                self._send_json(HTTPStatus.OK, self.server.state.duplicate_named_profile(body.get("id"), body.get("suffix")))
            elif rel == "/api/profiles/load":
                self._send_json(HTTPStatus.OK, self.server.state.load_named_profile(body.get("id")))
            elif rel == "/api/profiles/delete":
                self._send_json(HTTPStatus.OK, self.server.state.delete_named_profile(body.get("id")))
            elif rel == "/api/restore_backup":
                self._send_json(
                    HTTPStatus.OK, self.server.state.restore_backup(body.get("name"))
                )
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Ruta desconocida"})
        except VerificationMismatchError as exc:
            _logger.warning("Verificación RAM detectó diferencias antes de Flash: %s", exc.verification.get("diffs"))
            self._send_json(
                HTTPStatus.CONFLICT,
                {
                    "error": str(exc),
                    "verification": exc.verification,
                },
            )
        except Exception as exc:
            _logger.warning(
                "Error HTTP POST %s: %s",
                rel,
                _sanitize_diag_text(str(exc), (self.server.auth_token,)),
            )
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
