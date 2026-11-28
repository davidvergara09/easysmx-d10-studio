"""Desktop application launcher for EasySMX D10 Studio (Edge App shell + Tkinter fallback)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import List, Optional

from .server import StudioHTTPServer, StudioStateManager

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


def launch_studio_app(force_tk: bool = False) -> int:
    """Launch GameSir-style Web UI inside an isolated Edge App desktop window."""
    edge_exe = None if force_tk else find_edge_executable()
    if edge_exe is None:
        from .ui import run_app

        return run_app()

    state = StudioStateManager()
    state.start()
    server = StudioHTTPServer(state=state, auth_token=uuid.uuid4().hex)
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()

    profile_dir = tempfile.mkdtemp(prefix="easysmx_d10_studio_")
    _prepare_edge_profile(Path(profile_dir))
    cmd = _build_edge_app_cmd(edge_exe, profile_dir, url)
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        proc = subprocess.Popen(cmd)
        # Wait until user closes the Edge app window OR heartbeat expires cleanly after /api/bye
        while True:
            rc = proc.poll()
            if rc is not None:
                # Edge app may briefly hand off if another isolated helper exited; check heartbeat grace window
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
            time.sleep(0.25)
    finally:
        state.stop()
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                pass
        shutil.rmtree(profile_dir, ignore_errors=True)
    return 0
