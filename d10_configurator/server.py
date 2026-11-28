"""Local HTTP/1.1 Studio backend bridging Web UI and thread-safe ControllerSession."""

from __future__ import annotations

from dataclasses import asdict
import json
import mimetypes
import os
import pathlib
import queue
import secrets
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .hid_win32 import DevicePresence
from .protocol import (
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
    TriggerConfig,
    TurboEntry,
    clamp_int,
)
from .session import ControllerSession, SessionEvent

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


class StudioStateManager:
    """Thread-safe state coordinator between HTTP requests, ControllerSession, and watcher."""

    def __init__(self, session: Optional[ControllerSession] = None) -> None:
        self._lock = threading.RLock()
        self.profile = ControllerProfile()
        self.dirty_ram = False
        self.dirty_flash = False
        self.last_error: Optional[str] = None
        self.event_seq = 0
        self.last_event_kind: str = "init"
        self.last_heartbeat = time.monotonic()
        self.client_seen = False
        self.stop_event = threading.Event()
        self.session = session or ControllerSession(on_connection_event=self._on_session_event)

        self._watcher_thread: Optional[threading.Thread] = None

    def start(self) -> None:
        # Initial hardware probe in background so UI loads instantaneously
        threading.Thread(target=self.reconnect, daemon=True).start()
        self._watcher_thread = threading.Thread(target=self._watch_loop, daemon=True)
        self._watcher_thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.session.disconnect()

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
                pass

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
            pres = self.session.presence
            st = self.session.status
            inf = self.session.info
            return {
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
                "event_seq": self.event_seq,
                "last_event": self.last_event_kind,
                "error": self.last_error,
                "catalog": _spec_catalog(),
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

    def apply_ram(self, prof_dict: Dict[str, Any]) -> Dict[str, Any]:
        prof = _profile_from_dict(prof_dict)
        self.session.run_cmd(lambda c: c.apply_full_profile_ram(prof))
        with self._lock:
            self.profile = prof
            self.dirty_ram = False
            self.dirty_flash = True
            self.last_error = None
            return self.snapshot()

    def save_flash(self, prof_dict: Dict[str, Any]) -> Dict[str, Any]:
        prof = _profile_from_dict(prof_dict)

        def ops(c: D10Client) -> None:
            c.apply_full_profile_ram(prof)
            c.save_to_flash()

        self.session.run_cmd(ops)
        with self._lock:
            self.profile = prof
            self.dirty_ram = False
            self.dirty_flash = False
            self.last_error = None
            return self.snapshot()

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
        with self._lock:
            self.profile = prof
            self.dirty_ram = False
            self.dirty_flash = False
            self.last_error = None
            return self.snapshot()

    def telemetry_packet(self, after_seq: int) -> Dict[str, Any]:
        self.touch_heartbeat()
        seq, sample = self.session.get_latest_telemetry(after_seq)
        pres = self.session.presence
        st = self.session.status
        res: Dict[str, Any] = {
            "seq": seq,
            "connected": self.session.connected,
            "mode": pres.mode,
            "event_seq": self.event_seq,
            "battery_pct": st.battery_pct if st else None,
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


class _StudioHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: StudioHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, code: int, obj: Any) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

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
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> Dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0") or "0"
        length = int(raw_len)
        if length < 0 or length > 2 * 1024 * 1024:
            raise ValueError("Tamaño de petición JSON inválido")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Se esperaba un objeto JSON")
        return data

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        rel = parsed.path

        if rel == "/" or rel == "/index.html":
            self.server.bye_at = None
            self.server.state.touch_heartbeat()
            self._send_file(WEB_UI_DIR / "index.html")
            return

        if rel.startswith("/assets/"):
            name = pathlib.Path(rel[len("/assets/") :]).name
            self._send_file(WEB_UI_DIR / name)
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
            except Exception:
                after = -1
            self.server.bye_at = None
            self._send_json(HTTPStatus.OK, self.server.state.telemetry_packet(after))
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Ruta desconocida"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        rel = parsed.path
        if rel == "/api/bye":
            self.server.bye_at = time.monotonic()
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        try:
            body = self._read_json()
            if rel == "/api/reconnect":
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
                self._send_json(HTTPStatus.OK, self.server.state.apply_ram(prof_obj))
            elif rel == "/api/save_flash":
                prof_obj = body.get("profile")
                if not isinstance(prof_obj, dict):
                    raise ValueError("Campo 'profile' inválido o ausente")
                self._send_json(HTTPStatus.OK, self.server.state.save_flash(prof_obj))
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
            else:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Ruta desconocida"})
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
