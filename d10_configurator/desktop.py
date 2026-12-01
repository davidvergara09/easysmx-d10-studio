"""Desktop application launcher for EasySMX D10 Studio (Edge App window, browser fallback)."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import webbrowser
from typing import Any, Callable, Dict, List, Optional, Tuple

from .server import StudioHTTPServer, StudioStateManager
from .session import ControllerSession

_logger = logging.getLogger("easysmx_d10")

_EDGE_CANDIDATES = (
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
)

_EDGE_DISABLED_FEATURES = (
    "msImplicitSignin,"
    "msEdgeFre,"
    "msEdgeOnRamp,"
    "msEdgeAccountConsistency,"
    "msEdgeSignInPromo"
)


def default_edge_profile_dir(demo: bool = False) -> Path:
    """Persistent Edge --app profile (keeps window size/position between launches)."""
    name = "EdgeProfileDemo" if demo else "EdgeProfile"
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        return Path(local) / "EasySMX D10 Studio" / name
    return Path.home() / ".easysmx_d10_studio" / name


def _prepare_edge_profile(profile_dir: Path) -> None:
    """Pre-seed Edge profile flags so Windows MSA auto-signin/sync prompts never pop up.

    Existing Preferences are merged, not overwritten, so Edge keeps the saved window
    placement of the app window across launches.
    """
    profile_dir.mkdir(parents=True, exist_ok=True)
    first_run = profile_dir / "First Run"
    if not first_run.exists():
        first_run.write_text("", encoding="utf-8")
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs_path = default_dir / "Preferences"
    prefs: Dict[str, Any] = {}
    if prefs_path.is_file():
        try:
            loaded = json.loads(prefs_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prefs = loaded
        except (OSError, ValueError):
            prefs = {}
    signin = prefs.get("signin") if isinstance(prefs.get("signin"), dict) else {}
    signin.update({"allowed": False, "allowed_on_next_startup": False})
    prefs["signin"] = signin
    browser = prefs.get("browser") if isinstance(prefs.get("browser"), dict) else {}
    browser.update({"has_seen_welcome_page": True, "check_default_browser": False})
    prefs["browser"] = browser
    prefs_path.write_text(json.dumps(prefs), encoding="utf-8")


LEGACY_TEMP_PROFILE_PREFIX = "easysmx_d10_studio_"


def cleanup_legacy_temp_profiles(temp_root: Optional[Path] = None) -> int:
    """Remove leftover per-launch Edge profiles that versions <= 1.1.0 created in %TEMP%."""
    root = Path(temp_root) if temp_root is not None else Path(tempfile.gettempdir())
    removed = 0
    try:
        candidates = list(root.iterdir())
    except OSError:
        return 0
    for entry in candidates:
        if (
            entry.name.startswith(LEGACY_TEMP_PROFILE_PREFIX)
            and entry.is_dir()
            and not entry.is_symlink()
        ):
            shutil.rmtree(entry, ignore_errors=True)
            if not entry.exists():
                removed += 1
    return removed


SINGLE_INSTANCE_MUTEX = "Local\\EasySMX_D10_Studio_SingleInstance"
APP_WINDOW_TITLE = "EasySMX D10 Studio"
EDGE_WINDOW_CLASS = "Chrome_WidgetWin_1"
_ERROR_ALREADY_EXISTS = 183


class SingleInstanceLock:
    """Named Win32 mutex so two Studio instances never fight over the MI_02 HID handle."""

    def __init__(self, name: str = SINGLE_INSTANCE_MUTEX) -> None:
        self.name = name
        self._handle: Optional[int] = None
        self._kernel32: Any = None

    def acquire(self) -> bool:
        if os.name != "nt":
            return True
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = k32.CreateMutexW(None, False, self.name)
        err = ctypes.get_last_error()
        if not handle:
            return True  # Cannot create the mutex: do not block the user from starting.
        if err == _ERROR_ALREADY_EXISTS:
            k32.CloseHandle(handle)
            return False
        self._handle = handle
        self._kernel32 = k32
        return True

    def release(self) -> None:
        if self._handle and self._kernel32 is not None:
            self._kernel32.CloseHandle(self._handle)
        self._handle = None


def _focus_existing_window_or_notify() -> None:
    """Bring the running Studio window to the front, or explain why nothing opened."""
    if os.name != "nt":
        return
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        # Match the Edge/Chromium window class too: the Windows shell keeps proxy windows
        # (Windows.Internal.Shell.TabProxyWindow) with the same title for Alt+Tab.
        hwnd = user32.FindWindowW(EDGE_WINDOW_CLASS, APP_WINDOW_TITLE)
        if hwnd:
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return
        user32.MessageBoxW(
            None,
            "EasySMX D10 Studio ya se está ejecutando.\n"
            "Cierra la otra ventana antes de abrir una nueva.",
            APP_WINDOW_TITLE,
            0x40 | 0x40000,  # MB_ICONINFORMATION | MB_TOPMOST
        )
    except Exception:
        _logger.warning("No se pudo enfocar la instancia existente", exc_info=True)


def _build_edge_app_cmd(edge_exe: str, profile_dir: str, url: str) -> List[str]:
    return [
        edge_exe,
        f"--user-data-dir={profile_dir}",
        f"--app={url}",
        "--window-size=1320,840",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        f"--disable-features={_EDGE_DISABLED_FEATURES}",
        "--disable-extensions",
        "--disable-background-mode",
    ]


def find_edge_executable() -> Optional[str]:
    for cand in _EDGE_CANDIDATES:
        if os.path.isfile(cand):
            return cand
    found = shutil.which("msedge")
    if found and os.path.isfile(found):
        return found
    return None


def _demo_hid_scan(
    vid_filter: Optional[int] = None,
    include_all: bool = False,
) -> List[Dict[str, Any]]:
    """Simulated read-only HID scan list so --demo never invokes Win32 SetupAPI."""
    _ = (vid_filter, include_all)
    return [
        {
            "vid_hex": "0x11C0",
            "pid_hex": "0x5505",
            "mi_label": "MI_02",
            "product_name": "EasySMX D10 (Modo Demo)",
            "usage_page_hex": "0xFFA0",
            "usage_hex": "0x0001",
            "input_report_len": 64,
            "output_report_len": 64,
            "feature_report_len": 0,
            "suspect": True,
            "path": "DEMO\\VID_11C0&PID_5505&MI_02",
        }
    ]


def create_demo_state(
    demo_fail_after: Optional[int] = None,
    emit_telemetry: bool = True,
) -> Tuple[StudioStateManager, Callable[[], None]]:
    """Build an isolated StudioStateManager wired to DemoTransport & temp storage."""
    from .demo import demo_scan, make_demo_transport_factory

    tmp_root = Path(tempfile.mkdtemp(prefix="easysmx_d10_demo_"))
    backups_dir = tmp_root / "backups"
    logs_dir = tmp_root / "logs"

    session = ControllerSession(
        scan_fn=demo_scan,
        transport_factory=make_demo_transport_factory(
            fail_after_packets=demo_fail_after,
            emit_telemetry=emit_telemetry,
        ),
        backups_dir=backups_dir,
    )
    state = StudioStateManager(
        session=session,
        backups_dir=backups_dir,
        logs_dir=logs_dir,
        hid_scan_fn=_demo_hid_scan,
        demo_mode=True,
    )

    def _cleanup() -> None:
        state.stop()
        shutil.rmtree(tmp_root, ignore_errors=True)

    return state, _cleanup


def _should_stop_waiting(
    proc_running: bool,
    has_proc: bool,
    bye_at: Optional[float],
    client_seen: bool,
    last_heartbeat: float,
    now: float,
) -> bool:
    """Decide when the local backend may shut down.

    While the Edge app window process is alive the backend never exits on a stale
    heartbeat: minimized/occluded windows get their timers throttled and that must not
    kill the app. It exits once the page said goodbye (pagehide beacon) and did not
    come back, or once the window process is gone and no page is talking to us.
    """
    if has_proc and not proc_running:
        if bye_at is not None:
            return True
        idle = now - last_heartbeat
        # Edge may hand the window off to an already running process for the same
        # profile; keep serving while that window keeps the stream/heartbeat alive.
        return idle > 2.5 if client_seen else idle > 12.0
    return bye_at is not None and (now - bye_at) > 1.2


def launch_studio_app(
    demo: bool = False,
    demo_fail_after: Optional[int] = None,
) -> int:
    """Launch the Web UI inside a dedicated Edge App desktop window."""
    instance_lock: Optional[SingleInstanceLock] = None
    if not demo:
        instance_lock = SingleInstanceLock()
        if not instance_lock.acquire():
            _focus_existing_window_or_notify()
            return 0
    try:
        return _run_studio(demo=demo, demo_fail_after=demo_fail_after)
    finally:
        if instance_lock is not None:
            instance_lock.release()


def _run_studio(
    demo: bool,
    demo_fail_after: Optional[int],
) -> int:
    edge_exe = find_edge_executable()

    cleanup_legacy_temp_profiles()

    cleanup_demo: Optional[Callable[[], None]] = None
    if demo:
        state, cleanup_demo = create_demo_state(demo_fail_after=demo_fail_after)
    else:
        state = StudioStateManager()
    state.start()
    server = StudioHTTPServer(state=state, auth_token=secrets.token_hex(32))
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        if edge_exe is not None:
            profile_dir = default_edge_profile_dir(demo=demo)
            _prepare_edge_profile(profile_dir)
            cmd = _build_edge_app_cmd(edge_exe, str(profile_dir), url)
            proc = subprocess.Popen(cmd)
        else:
            # No Microsoft Edge (rare on Windows 10/11, normal on Linux/macOS demo):
            # open the default browser; closing the tab ends the app via /api/bye.
            _logger.warning("Microsoft Edge no encontrado; se abre el navegador predeterminado")
            print(f"EasySMX D10 Studio disponible en: {url}", flush=True)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        while not _should_stop_waiting(
            proc_running=proc is not None and proc.poll() is None,
            has_proc=proc is not None,
            bye_at=server.bye_at,
            client_seen=state.client_seen,
            last_heartbeat=state.last_heartbeat,
            now=time.monotonic(),
        ):
            time.sleep(0.25)
    except KeyboardInterrupt:
        pass
    finally:
        if cleanup_demo is not None:
            cleanup_demo()
        else:
            state.stop()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            _logger.exception("Error cerrando servidor HTTP local")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                _logger.warning("No se pudo terminar el proceso Edge limpiamente", exc_info=True)
    return 0
