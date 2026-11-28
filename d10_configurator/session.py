"""Thread-safe controller connection manager with hot-plug and X-Input/D-Input recovery."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional, Tuple

from .hid_win32 import (
    DeviceDisconnectedError,
    DevicePresence,
    Win32HidTransport,
    scan_connection_state,
)
from .protocol import (
    ControllerProfile,
    D10Client,
    DeviceInfo,
    DeviceStatus,
    TelemetrySample,
    decode_telemetry,
    is_telemetry_report,
)

# Event tuple emitted to UI observer: (event_kind, presence, profile_or_none, error_or_none)
SessionEvent = Tuple[str, DevicePresence, Optional[ControllerProfile], Optional[str]]


class ControllerSession:
    """Manages MI_02 lifecycle, 500Hz telemetry reader, and transparent USB reconnect."""

    def __init__(
        self,
        scan_fn: Callable[[], DevicePresence] = scan_connection_state,
        transport_factory: Callable[[str], Any] = Win32HidTransport,
        client_factory: Callable[[Any], D10Client] = D10Client,
        on_connection_event: Optional[Callable[[SessionEvent], None]] = None,
    ) -> None:
        self._scan_fn = scan_fn
        self._transport_factory = transport_factory
        self._client_factory = client_factory
        self._on_connection_event = on_connection_event

        self._lifecycle_lock = threading.Lock()
        self._io_lock = threading.RLock()
        self._sample_lock = threading.Lock()
        self._pause_telem = threading.Event()
        self._stop_telem = threading.Event()
        self._telem_thread: Optional[threading.Thread] = None
        self._latest_sample: Optional[TelemetrySample] = None
        self._telem_seq: int = 0

        self.transport: Optional[Any] = None
        self.client: Optional[D10Client] = None
        self.presence: DevicePresence = DevicePresence(mode="disconnected")
        self.status: Optional[DeviceStatus] = None
        self.info: Optional[DeviceInfo] = None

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

    def _handle_unexpected_disconnect(self) -> DevicePresence:
        """Tear down a broken HID handle without joining _telem_thread from itself."""
        with self._lifecycle_lock:
            self._stop_telem.set()
            self._pause_telem.set()
            self._close_io_locked()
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
                                    with self._sample_lock:
                                        self._latest_sample = sample
                                        self._telem_seq += 1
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
                    raise RuntimeError("No se detectó el mando en modo D-Input (MI_02).")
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

    def get_latest_telemetry(self, after_seq: int = -1) -> Tuple[int, Optional[TelemetrySample]]:
        with self._sample_lock:
            if self._telem_seq == after_seq or self._latest_sample is None:
                return self._telem_seq, None
            return self._telem_seq, self._latest_sample
