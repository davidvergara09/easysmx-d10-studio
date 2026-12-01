"""Desktop application launcher for EasySMX D10 Studio (Edge App shell + Tkinter fallback)."""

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


def _prepare_edge_profile(profile_dir: Path) -> None:
    """Pre-seed Edge profile flags so Windows MSA auto-signin/sync prompts never pop up."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "First Run").write_text("", encoding="utf-8")
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    prefs = {
        "signin": {"allowed": False, "allowed_on_next_startup": False},
        "browser": {"has_seen_welcome_page": True, "check_default_browser": False},
    }
    (default_dir / "Preferences").write_text(json.dumps(prefs), encoding="utf-8")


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


def launch_studio_app(
    force_tk: bool = False,
    demo: bool = False,
    demo_fail_after: Optional[int] = None,
) -> int:
    """Launch GameSir-style Web UI inside an isolated Edge App desktop window."""
    edge_exe = None if force_tk else find_edge_executable()
    if edge_exe is None and (force_tk or not demo):
        from .ui import run_app

        return run_app()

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

    profile_dir = tempfile.mkdtemp(prefix="easysmx_d10_studio_")
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        if edge_exe is not None:
            _prepare_edge_profile(Path(profile_dir))
            cmd = _build_edge_app_cmd(edge_exe, profile_dir, url)
            proc = subprocess.Popen(cmd)
        else:
            # Cross-platform --demo fallback when MS Edge is unavailable (Linux/macOS)
            print(f"EasySMX D10 Studio (MODO DEMO) disponible en: {url}", flush=True)
            try:
                webbrowser.open(url)
            except Exception:
                pass

        # Wait until user closes browser window OR heartbeat expires after /api/bye
        while True:
            if proc is not None:
                rc = proc.poll()
                if rc is not None:
                    if server.bye_at is not None:
                        break
                    if state.client_seen and (time.monotonic() - state.last_heartbeat) > 2.5:
                        break
                    if not state.client_seen and (time.monotonic() - state.last_heartbeat) > 12.0:
                        break
                elif server.bye_at is not None and (time.monotonic() - server.bye_at) > 1.2:
                    break
                elif state.client_seen and (time.monotonic() - state.last_heartbeat) > 8.0:
                    break
            else:
                if server.bye_at is not None and (time.monotonic() - server.bye_at) > 1.2:
                    break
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
        shutil.rmtree(profile_dir, ignore_errors=True)
    return 0
