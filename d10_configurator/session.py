"""Thread-safe controller connection manager with hot-plug and X-Input/D-Input recovery."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .hid_win32 import (
    DeviceDisconnectedError,
    DevicePresence,
    Win32HidTransport,
    scan_connection_state,
)
from .protocol import (
    BackButtonMacro,
    ControllerProfile,
    D10Client,
    DeviceInfo,
    DeviceStatus,
    TelemetrySample,
    decode_telemetry,
    is_telemetry_report,
)
from .verify import WritePlan, plan_profile_writes

# Event tuple emitted to UI observer: (event_kind, presence, profile_or_none, error_or_none)
SessionEvent = Tuple[str, DevicePresence, Optional[ControllerProfile], Optional[str]]

BACKUP_FILENAME_RE = re.compile(r"\Ad10_\d{8}_\d{6}\.json\Z")
MAX_BACKUPS = 20

STUDIO_LOGGER_NAME = "easysmx_d10"
LOG_FILENAME = "studio.log"
LOG_MAX_BYTES = 1_048_576
LOG_BACKUP_COUNT = 3

_logger = logging.getLogger(STUDIO_LOGGER_NAME)


def telemetry_clock() -> float:
    """High-resolution monotonic clock for telemetry timestamps and macro recording.

    `time.monotonic()` on Windows before Python 3.13 ticks every ~15.6 ms, which
    collapses consecutive 500 Hz samples onto one timestamp and splits recorded chords
    into separate macro steps. `perf_counter()` uses QueryPerformanceCounter everywhere.
    """
    return time.perf_counter()


_log_lock = threading.Lock()
_active_file_handler: Optional[RotatingFileHandler] = None
_active_log_path: Optional[Path] = None


def default_backups_dir() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "EasySMX D10 Studio" / "backups"
    return Path.home() / ".easysmx_d10_studio" / "backups"


def default_logs_dir() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "EasySMX D10 Studio" / "logs"
    return Path.home() / ".easysmx_d10_studio" / "logs"


def configure_studio_logging(
    logs_dir: Optional[Path] = None,
    max_bytes: int = LOG_MAX_BYTES,
    backup_count: int = LOG_BACKUP_COUNT,
) -> Path:
    """Attach a 1 MB x 3 RotatingFileHandler to the studio logger (idempotent per dir)."""
    global _active_file_handler, _active_log_path
    target_dir = Path(logs_dir) if logs_dir is not None else default_logs_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = (target_dir / LOG_FILENAME).resolve()

    with _log_lock:
        if (
            _active_file_handler is not None
            and _active_log_path == log_path
            and _active_file_handler in _logger.handlers
            and _active_file_handler.maxBytes == max_bytes
            and _active_file_handler.backupCount == backup_count
        ):
            return log_path

        if _active_file_handler is not None:
            _logger.removeHandler(_active_file_handler)
            try:
                _active_file_handler.close()
            except Exception:
                pass
            _active_file_handler = None
            _active_log_path = None

        handler = RotatingFileHandler(
            log_path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        handler.setLevel(logging.INFO)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        _logger.setLevel(logging.INFO)
        _logger.addHandler(handler)
        _active_file_handler = handler
        _active_log_path = log_path
    return log_path


def close_studio_logging() -> None:
    """Close and detach active log file handler cleanly (Windows file lock cleanup)."""
    global _active_file_handler, _active_log_path
    with _log_lock:
        if _active_file_handler is not None:
            _logger.removeHandler(_active_file_handler)
            try:
                _active_file_handler.close()
            except Exception:
                pass
            _active_file_handler = None
            _active_log_path = None


def _clone_profile(prof: ControllerProfile) -> ControllerProfile:
    return ControllerProfile.from_json(prof.to_json())


class ProfileBackupManager:
    """Manages timestamped JSON profile backups with automatic rotation."""

    def __init__(self, backups_dir: Optional[Path] = None, max_backups: int = MAX_BACKUPS) -> None:
        self._explicit_dir = Path(backups_dir) if backups_dir is not None else None
        self.max_backups = max(1, int(max_backups))

    @property
    def backups_dir(self) -> Path:
        return self._explicit_dir if self._explicit_dir is not None else default_backups_dir()

    def _valid_files(self) -> List[Path]:
        bdir = self.backups_dir
        if not bdir.is_dir():
            return []
        files = [
            p
            for p in bdir.iterdir()
            if p.is_file() and not p.is_symlink() and BACKUP_FILENAME_RE.fullmatch(p.name)
        ]
        files.sort(key=lambda p: p.name)
        return files

    def has_backups(self) -> bool:
        return len(self._valid_files()) > 0

    def save_backup(self, prof: ControllerProfile, now: Optional[datetime] = None) -> Path:
        bdir = self.backups_dir
        bdir.mkdir(parents=True, exist_ok=True)
        ts = now or datetime.now()
        while True:
            name = f"d10_{ts.strftime('%Y%m%d_%H%M%S')}.json"
            target = bdir / name
            if not target.exists():
                break
            ts = ts + timedelta(seconds=1)
        target.write_text(prof.to_json(), encoding="utf-8")
        self._rotate()
        return target

    def _rotate(self) -> None:
        files = self._valid_files()
        excess = len(files) - self.max_backups
        if excess > 0:
            for old in files[:excess]:
                try:
                    old.unlink()
                except OSError:
                    pass

    def list_backups(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for p in reversed(self._valid_files()):
            st = p.stat()
            stamp = p.stem[4:]  # YYYYMMDD_HHMMSS
            try:
                dt = datetime.strptime(stamp, "%Y%m%d_%H%M%S")
                created_at = dt.strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                created_at = stamp
            out.append({"name": p.name, "created_at": created_at, "size": int(st.st_size)})
        return out

    def load_backup(self, name: str) -> ControllerProfile:
        if not isinstance(name, str) or not BACKUP_FILENAME_RE.fullmatch(name):
            raise ValueError("Nombre de respaldo inválido.")
        base = self.backups_dir.resolve()
        target = (base / name).resolve()
        if target.parent != base or target.is_symlink():
            raise ValueError("Ruta de respaldo inválida.")
        if not target.is_file():
            raise ValueError(f"Respaldo no encontrado: {name}")
        return ControllerProfile.from_json(target.read_text(encoding="utf-8"))


class ControllerSession:
    """Manages MI_02 lifecycle, 500Hz telemetry reader, and transparent USB reconnect."""

    def __init__(
        self,
        scan_fn: Callable[[], DevicePresence] = scan_connection_state,
        transport_factory: Callable[[str], Any] = Win32HidTransport,
        client_factory: Callable[[Any], D10Client] = D10Client,
        on_connection_event: Optional[Callable[[SessionEvent], None]] = None,
        backups_dir: Optional[Path] = None,
    ) -> None:
        self._scan_fn = scan_fn
        self._transport_factory = transport_factory
        self._client_factory = client_factory
        self._on_connection_event = on_connection_event
        self.backup_manager = ProfileBackupManager(backups_dir=backups_dir)

        self._lifecycle_lock = threading.Lock()
        self._io_lock = threading.RLock()
        self._sample_lock = threading.Lock()
        self._pause_telem = threading.Event()
        self._stop_telem = threading.Event()
        self._telem_thread: Optional[threading.Thread] = None
        self._latest_sample: Optional[TelemetrySample] = None
        self._telem_seq: int = 0
        self._telem_queue: deque[Tuple[int, float, TelemetrySample]] = deque(maxlen=4096)

        self.transport: Optional[Any] = None
        self.client: Optional[D10Client] = None
        self.presence: DevicePresence = DevicePresence(mode="disconnected")
        self.status: Optional[DeviceStatus] = None
        self.info: Optional[DeviceInfo] = None
        self.last_device_profile: Optional[ControllerProfile] = None
        # What this app session itself committed to Flash on the current connection. Unknown
        # (None) after every (re)connect, so a Flash write is only skipped when it is provably
        # redundant: the controller could have been changed elsewhere in between.
        self.flash_profile: Optional[ControllerProfile] = None
        # Device RAM read right before the last apply (used for "undo").
        self.last_pre_apply_profile: Optional[ControllerProfile] = None
        self._session_backup_created: bool = False

    @property
    def connected(self) -> bool:
        tr = self.transport
        return (
            self.client is not None
            and tr is not None
            and bool(getattr(tr, "is_alive", True))
        )

    def _emit_event(
        self,
        kind: str,
        pres: DevicePresence,
        prof: Optional[ControllerProfile] = None,
        err: Optional[str] = None,
    ) -> None:
        cb = self._on_connection_event
        if cb is not None:
            cb((kind, pres, prof, err))

    def _stop_telem_thread(self) -> None:
        self._stop_telem.set()
        self._pause_telem.set()
        th = self._telem_thread
        if th is not None and th.is_alive() and threading.current_thread() is not th:
            th.join(timeout=0.35)
        self._telem_thread = None

    def _close_io_locked(self) -> None:
        with self._io_lock:
            if self.transport is not None:
                try:
                    self.transport.close()
                except Exception:
                    pass
            self.transport = None
            self.client = None

    def _start_telem_thread(self) -> None:
        if self._telem_thread is not None and self._telem_thread.is_alive():
            self._pause_telem.clear()
            return
        self._stop_telem.clear()
        self._pause_telem.clear()
        self._telem_thread = threading.Thread(target=self._telem_loop, daemon=True)
        self._telem_thread.start()

    def scan_and_connect(
        self,
        read_profile: bool = True,
    ) -> Tuple[DevicePresence, Optional[ControllerProfile], Optional[str]]:
        with self._lifecycle_lock:
            self._stop_telem_thread()
            self._close_io_locked()
            pres, prof, err = self._open_dinput_locked(read_profile=read_profile)
            if err is None and pres.mode == "dinput":
                self._start_telem_thread()
            return pres, prof, err

    def _open_dinput_locked(
        self,
        read_profile: bool = True,
    ) -> Tuple[DevicePresence, Optional[ControllerProfile], Optional[str]]:
        pres = self._scan_fn()
        self.presence = pres
        self.flash_profile = None
        if pres.mode != "dinput" or not pres.mi02_path:
            return pres, None, None

        with self._io_lock:
            tr = None
            try:
                tr = self._transport_factory(pres.mi02_path)
                client = self._client_factory(tr)
                status = client.read_status()
                info = client.read_info()
                prof = client.read_profile() if read_profile else None
                self.status = status
                self.info = info
                self.transport = tr
                self.client = client
                if prof is not None:
                    self.last_device_profile = _clone_profile(prof)
                    try:
                        self.backup_manager.save_backup(prof)
                        self._session_backup_created = True
                    except OSError:
                        pass
                else:
                    self._session_backup_created = False
                return pres, prof, None
            except Exception as exc:
                if tr is not None:
                    try:
                        tr.close()
                    except Exception:
                        pass
                self.transport = None
                self.client = None
                return pres, None, str(exc)

    def disconnect(self) -> None:
        with self._lifecycle_lock:
            self._stop_telem_thread()
            self._close_io_locked()
            self._session_backup_created = False
            self.flash_profile = None

    def _handle_unexpected_disconnect(self) -> DevicePresence:
        """Tear down a broken HID handle without joining _telem_thread from itself."""
        with self._lifecycle_lock:
            self._stop_telem.set()
            self._pause_telem.set()
            self._close_io_locked()
            self._session_backup_created = False
            try:
                pres = self._scan_fn()
            except Exception:
                pres = DevicePresence(mode="disconnected")
            self.presence = pres
            if threading.current_thread() is self._telem_thread:
                self._telem_thread = None
            return pres

    def _telem_loop(self) -> None:
        """Continuously drain 500Hz telemetry packets so OS ring buffer stays empty."""
        while not self._stop_telem.is_set():
            if self._pause_telem.is_set() or self.transport is None:
                time.sleep(0.004)
                continue

            got_any = False
            lost_msg: Optional[str] = None
            with self._io_lock:
                tr = self.transport
                if tr is not None and not self._pause_telem.is_set() and not self._stop_telem.is_set():
                    try:
                        for idx in range(24):
                            if self._pause_telem.is_set() or self._stop_telem.is_set():
                                break
                            rep = tr.read_report(timeout_ms=6 if idx == 0 else 1)
                            if not rep:
                                break
                            if is_telemetry_report(rep):
                                sample = decode_telemetry(rep)
                                if sample:
                                    got_any = True
                                    # Nota de precisión temporal: `now_ts` es el timestamp de lectura
                                    # en el host (los reportes del mando no traen reloj de dispositivo).
                                    # Además, `HidD_SetNumInputBuffers=16` en Win32HidTransport (~32 ms a
                                    # 500 Hz) limita la tolerancia ante retrasos de lectura en el hilo.
                                    now_ts = telemetry_clock()
                                    with self._sample_lock:
                                        self._latest_sample = sample
                                        self._telem_seq += 1
                                        self._telem_queue.append(
                                            (self._telem_seq, now_ts, sample)
                                        )
                    except DeviceDisconnectedError as exc:
                        lost_msg = str(exc)
                    except OSError as exc:
                        lost_msg = str(exc)
                    except Exception:
                        time.sleep(0.02)

            if lost_msg is not None and not self._stop_telem.is_set():
                pres = self._handle_unexpected_disconnect()
                self._emit_event("lost", pres, None, lost_msg)
                return

            if not got_any:
                time.sleep(0.002)

    def _reopen_transport_for_cmd(self, max_wait_s: float = 1.2) -> bool:
        """Wait briefly for D-Input MI_02 and re-open handle without discarding UI edits."""
        deadline = time.monotonic() + max(0.1, max_wait_s)
        while True:
            with self._lifecycle_lock:
                self._stop_telem_thread()
                self._close_io_locked()
                pres, _, err = self._open_dinput_locked(read_profile=False)
                if pres.mode == "dinput" and err is None and self.connected:
                    self._start_telem_thread()
                    self._emit_event("reconnected_keep_edits", pres, None, None)
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.22)

    def run_cmd(self, fn: Callable[[D10Client], Any]) -> Any:
        """Execute a command safely, transparently recovering from X-Input -> D-Input mode switches."""
        if not self.connected:
            self._reopen_transport_for_cmd(max_wait_s=0.9)

        self._pause_telem.set()
        try:
            for attempt in range(2):
                with self._io_lock:
                    if not self.connected or self.client is None:
                        if attempt == 0:
                            pass
                        else:
                            mode_hint = (
                                "en modo X-Input"
                                if self.presence.mode == "xinput"
                                else "desconectado"
                            )
                            raise RuntimeError(
                                f"Mando {mode_hint}. Cambia el mando a modo D-Input para enviar ajustes."
                            )
                    else:
                        try:
                            return fn(self.client)
                        except (DeviceDisconnectedError, OSError) as exc:
                            if attempt == 1:
                                pres = self._handle_unexpected_disconnect()
                                self._emit_event("lost", pres, None, str(exc))
                                raise RuntimeError(
                                    "Se perdió la conexión con el mando durante el envío. Verifica que siga en modo D-Input."
                                ) from exc

                # Recover outside _io_lock cleanly if attempt 0 failed or handle wasn't connected
                recovered = self._reopen_transport_for_cmd(max_wait_s=1.2)
                self._pause_telem.set()
                if not recovered:
                    pres = self._scan_fn()
                    self.presence = pres
                    self._emit_event("lost", pres, None, "Mando no disponible en modo D-Input")
                    if pres.mode == "xinput":
                        raise RuntimeError(
                            "El mando está actualmente en modo X-Input. Pásalo a D-Input y vuelve a intentarlo."
                        )
                    raise RuntimeError(
                        "No se encuentra el mando. Conéctalo con el cable y ponlo en modo D-Input (Select + Start 2 s)."
                    )
        finally:
            if not self._stop_telem.is_set():
                self._pause_telem.clear()

    def poll_usb_watcher(self, has_unsaved_edits: bool) -> Optional[SessionEvent]:
        """Check for USB plug-in / X-Input <-> D-Input transitions when idle."""
        # Fast exit if actively connected and healthy
        if self.connected:
            return None

        with self._lifecycle_lock:
            if self.connected:
                return None
            prev_mode = self.presence.mode
            prev_instances = tuple(self.presence.usb_instances)
            pres = self._scan_fn()
            if pres.mode == "dinput" and pres.mi02_path:
                read_prof = not has_unsaved_edits
                pres2, prof, err = self._open_dinput_locked(read_profile=read_prof)
                if err is None and pres2.mode == "dinput" and self.connected:
                    self._start_telem_thread()
                    kind = "reconnected" if read_prof else "reconnected_keep_edits"
                    return (kind, pres2, prof, None)
                return ("presence_changed", pres2, None, err)

            self.presence = pres
            if pres.mode != prev_mode or tuple(pres.usb_instances) != prev_instances:
                return ("presence_changed", pres, None, None)
            return None

    def apply_profile(
        self,
        prof: ControllerProfile,
        save_flash: bool = False,
        full_write: bool = False,
    ) -> Dict[str, Any]:
        """Apply profile to RAM (and optionally Flash) with pre-flash backup and best-effort RAM rollback.

        Unless `full_write` is set, the device RAM is read first and only the sections that
        differ are written (a few commands instead of ~45). Reading the live state, rather
        than trusting a cache, also catches changes made with on-controller button combos.
        Returns the write plan summary.
        """

        def _op(client: D10Client) -> Dict[str, Any]:
            current: Optional[ControllerProfile] = None
            if not full_write:
                try:
                    current = client.read_profile()
                except (DeviceDisconnectedError, OSError):
                    raise
                except Exception as exc:
                    _logger.warning("No se pudo leer la RAM antes de aplicar; se escribe todo: %s", exc)
                    current = None
            pre = current or self.last_device_profile
            self.last_pre_apply_profile = _clone_profile(pre) if pre is not None else None

            if save_flash and (
                not self._session_backup_created or not self.backup_manager.has_backups()
            ):
                device_prof = current or client.read_profile()
                self.last_device_profile = _clone_profile(device_prof)
                self.backup_manager.save_backup(device_prof)
                self._session_backup_created = True
            elif self.last_device_profile is None:
                device_prof = current or client.read_profile()
                self.last_device_profile = _clone_profile(device_prof)

            baseline = (
                _clone_profile(self.last_device_profile)
                if self.last_device_profile is not None
                else None
            )
            plan = plan_profile_writes(prof, current)
            steps = self._steps_for_plan(client, prof, plan)
            if save_flash:
                steps.append(("guardar en Flash", client.save_to_flash))

            for step_name, fn_step in steps:
                try:
                    fn_step()
                except DeviceDisconnectedError:
                    if not getattr(client.transport, "is_alive", False):
                        raise
                    rb_msg = self._best_effort_rollback(client, baseline)
                    raise RuntimeError(
                        f"Fallo en el paso '{step_name}': {step_name} interrumpido. {rb_msg}"
                    )
                except Exception as exc:
                    rb_msg = self._best_effort_rollback(client, baseline)
                    raise RuntimeError(
                        f"Fallo en el paso '{step_name}' ({exc}). {rb_msg}"
                    ) from exc

            if save_flash:
                self.last_device_profile = _clone_profile(prof)
                self.flash_profile = _clone_profile(prof)
            summary = plan.summary()
            _logger.info(
                "Perfil aplicado en RAM: full=%s secciones=%s",
                summary["full"],
                ",".join(summary["sections"]) or "ninguna",
            )
            return summary

        return self.run_cmd(_op)

    @staticmethod
    def _steps_for_plan(
        client: D10Client, prof: ControllerProfile, plan: WritePlan
    ) -> List[Tuple[str, Callable[[], None]]]:
        if plan.full:
            return [
                ("reasignaciones y macros", lambda: client.apply_all_remaps_and_macros(prof)),
                ("iluminación RGB", lambda: client.apply_rgb(prof.rgb)),
                ("sticks y gatillos", lambda: client.apply_sticks_and_triggers(prof)),
                ("vibración", lambda: client.apply_rumble(prof.rumble)),
                ("turbo", lambda: client.apply_turbos(prof.turbos)),
            ]

        steps: List[Tuple[str, Callable[[], None]]] = []
        if plan.remap_srcs or plan.back_buttons:

            def _remaps_and_macros() -> None:
                for src in plan.remap_srcs:
                    client.apply_remap(src, prof.remaps.get(src, src))
                for code in plan.back_buttons:
                    macro = prof.macros.get(code, BackButtonMacro(code))
                    client.apply_back_button(macro, prof.remaps.get(code, code))

            steps.append(("reasignaciones y macros", _remaps_and_macros))
        if plan.rgb:
            steps.append(("iluminación RGB", lambda: client.apply_rgb(prof.rgb)))
        if plan.sticks_triggers:
            steps.append(("sticks y gatillos", lambda: client.apply_sticks_and_triggers(prof)))
        if plan.rumble:
            steps.append(("vibración", lambda: client.apply_rumble(prof.rumble)))
        if plan.turbo_codes:
            steps.append(
                (
                    "turbo",
                    lambda: client.apply_turbos(
                        {c: prof.turbos[c] for c in plan.turbo_codes if c in prof.turbos}
                    ),
                )
            )
        return steps

    def commit_flash_only(self, prof: ControllerProfile) -> None:
        """Create session pre-flash backup if needed and commit verified RAM to Flash."""

        def _op(client: D10Client) -> None:
            if not self._session_backup_created or not self.backup_manager.has_backups():
                backup_src = self.last_device_profile or client.read_profile()
                self.backup_manager.save_backup(backup_src)
                self._session_backup_created = True
            client.save_to_flash()
            self.last_device_profile = _clone_profile(prof)
            self.flash_profile = _clone_profile(prof)

        self.run_cmd(_op)

    def _best_effort_rollback(
        self, client: D10Client, baseline: Optional[ControllerProfile]
    ) -> str:
        if baseline is None:
            return "No había respaldo previo del dispositivo para ejecutar rollback en RAM."
        try:
            client.apply_full_profile_ram(baseline)
            return "Rollback en RAM exitoso: se restauró el perfil anterior en el mando (no se tocó Flash)."
        except Exception as rb_exc:
            return f"El rollback automático en RAM falló ({rb_exc})."

    def get_latest_telemetry(self, after_seq: int = -1) -> Tuple[int, Optional[TelemetrySample]]:
        with self._sample_lock:
            if self._telem_seq == after_seq or self._latest_sample is None:
                return self._telem_seq, None
            return self._telem_seq, self._latest_sample

    def get_telemetry_seq(self) -> int:
        with self._sample_lock:
            return self._telem_seq

    def get_telemetry_since(
        self, after_seq: int = 0
    ) -> Tuple[int, List[Tuple[float, TelemetrySample]]]:
        """Return all buffered (monotonic_ts, TelemetrySample) entries after `after_seq`."""
        with self._sample_lock:
            entries = [
                (ts, sample)
                for seq, ts, sample in self._telem_queue
                if seq > after_seq
            ]
            return self._telem_seq, entries
