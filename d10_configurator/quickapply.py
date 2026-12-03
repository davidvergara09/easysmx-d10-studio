"""Activate a saved profile without opening the window (desktop shortcuts), plus shortcut creation.

    EasySMX D10 Studio.exe --apply-profile <profile id or name>

Runs headless: connects over USB (D-Input), activates the profile exactly like the
"Activate" button (RAM write + readback verification + Flash), shows a Windows
notification with the result and exits. Exit codes: 0 ok, 2 controller not found,
3 Studio already open, 4 profile not found, 5 activation failed.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional

_logger = logging.getLogger("easysmx_d10")

EXIT_OK = 0
EXIT_NO_CONTROLLER = 2
EXIT_APP_RUNNING = 3
EXIT_NO_PROFILE = 4
EXIT_FAILED = 5

APP_TITLE = "EasySMX D10 Studio"

_MESSAGES = {
    "es": {
        "ok": "«{name}» activado y guardado en el mando.",
        "no_controller": "No se encuentra el mando. Conéctalo con el cable y ponlo en modo D-Input (Select + Start 2 s).",
        "app_running": "EasySMX D10 Studio está abierto. Activa el perfil desde la app o ciérrala primero.",
        "no_profile": "No existe el perfil «{name}». Puede que lo hayas renombrado o borrado.",
        "failed": "No se pudo activar «{name}»: {error}",
    },
    "en": {
        "ok": "“{name}” activated and saved on the controller.",
        "no_controller": "The controller can't be found. Connect it with the cable and switch it to D-Input (Select + Start for 2 s).",
        "app_running": "EasySMX D10 Studio is open. Activate the profile from the app or close it first.",
        "no_profile": "There's no profile called “{name}”. It may have been renamed or deleted.",
        "failed": "Couldn't activate “{name}”: {error}",
    },
}

# Template names are stored in Spanish; show them translated in English notifications.
_TEMPLATE_NAMES_EN = {"FPS competitivo": "Competitive FPS", "Carreras": "Racing", "Plataformas": "Platformer"}


def windows_ui_language() -> str:
    """'es' when Windows' display language is Spanish, else 'en'."""
    if os.name != "nt":
        return "en"
    try:
        import ctypes

        langid = ctypes.WinDLL("kernel32").GetUserDefaultUILanguage()
        return "es" if (langid & 0x3FF) == 0x0A else "en"
    except Exception:
        return "en"


def message(lang: str, key: str, **values: Any) -> str:
    table = _MESSAGES.get(lang, _MESSAGES["en"])
    if lang == "en" and "name" in values:
        values["name"] = _TEMPLATE_NAMES_EN.get(values["name"], values["name"])
    return table[key].format(**values)


def find_profile_id(library: Any, ref: str) -> Optional[Dict[str, Any]]:
    """Look a profile up by id first, then by (case-insensitive) name."""
    items = library.list()
    for item in items:
        if item["id"] == ref:
            return item
    wanted = " ".join(str(ref).split()).casefold()
    for item in items:
        if item["name"].casefold() == wanted:
            return item
    return None


def notify(title: str, text: str, error: bool = False) -> None:
    """Windows notification (tray balloon, shown as a toast on Windows 10/11)."""
    if os.name != "nt":
        print(f"{title}: {text}", flush=True)
        return
    try:
        _balloon(title, text, error)
    except Exception:
        _logger.warning("No se pudo mostrar la notificación", exc_info=True)


def _balloon(title: str, text: str, error: bool) -> None:
    import ctypes
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT), ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD), ("guidItem", _GUID), ("hBalloonIcon", wintypes.HICON),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.LoadImageW.restype = wintypes.HANDLE
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadIconW.restype = wintypes.HICON
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
    shell32.ExtractIconW.restype = wintypes.HICON
    shell32.ExtractIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

    hwnd = user32.CreateWindowExW(0, "STATIC", APP_TITLE, 0, 0, 0, 0, 0, None, None, None, None)
    icon = None
    if getattr(sys, "frozen", False):
        icon = shell32.ExtractIconW(None, sys.executable, 0)
    else:
        ico = Path(__file__).resolve().parents[1] / "assets" / "icon.ico"
        if ico.is_file():
            icon = user32.LoadImageW(None, str(ico), 1, 0, 0, 0x10 | 0x40)  # IMAGE_ICON, LR_LOADFROMFILE|LR_DEFAULTSIZE
    if not icon:
        icon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION

    nid = NOTIFYICONDATAW()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
    nid.hWnd = hwnd
    nid.uID = 1
    nid.uFlags = 0x2 | 0x4 | 0x10  # NIF_ICON | NIF_TIP | NIF_INFO
    nid.hIcon = icon
    nid.szTip = APP_TITLE
    nid.szInfoTitle = title[:63]
    nid.szInfo = text[:255]
    nid.dwInfoFlags = 0x3 if error else 0x1  # NIIF_ERROR / NIIF_INFO
    shell32.Shell_NotifyIconW(0, ctypes.byref(nid))  # NIM_ADD
    time.sleep(6)
    shell32.Shell_NotifyIconW(2, ctypes.byref(nid))  # NIM_DELETE
    if hwnd:
        user32.DestroyWindow(hwnd)


def run_apply_profile(
    ref: str,
    *,
    state_factory: Optional[Callable[[], Any]] = None,
    lock_factory: Optional[Callable[[], Any]] = None,
    notifier: Callable[..., None] = notify,
    lang: Optional[str] = None,
) -> int:
    """Headless one-shot activation used by desktop shortcuts."""
    from .desktop import SingleInstanceLock
    from .server import StudioStateManager

    lock = (lock_factory or SingleInstanceLock)()
    if not lock.acquire():
        lang = lang or windows_ui_language()
        notifier(APP_TITLE, message(lang, "app_running"), error=True)
        return EXIT_APP_RUNNING
    state = None
    try:
        state = (state_factory or StudioStateManager)()
        lang = lang or state.settings.get("language") or windows_ui_language()
        item = find_profile_id(state.library, ref)
        if item is None:
            notifier(APP_TITLE, message(lang, "no_profile", name=ref), error=True)
            return EXIT_NO_PROFILE
        state.reconnect()
        if not state.session.connected:
            notifier(APP_TITLE, message(lang, "no_controller"), error=True)
            return EXIT_NO_CONTROLLER
        try:
            state.activate_profile(item["id"])
        except Exception as exc:  # verification mismatch, disconnect mid-write, ...
            _logger.warning("Activación sin ventana fallida: %s", exc)
            notifier(APP_TITLE, message(lang, "failed", name=item["name"], error=exc), error=True)
            return EXIT_FAILED
        _logger.info("Perfil activado desde acceso directo: %s", item["id"])
        notifier(APP_TITLE, message(lang, "ok", name=item["name"]))
        return EXIT_OK
    finally:
        if state is not None:
            state.stop()
        lock.release()


# ---------------------------------------------------------------------------
# Desktop shortcuts
# ---------------------------------------------------------------------------

_INVALID_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


@dataclass(frozen=True)
class ShortcutSpec:
    path: Path
    target: str
    arguments: str
    working_dir: str
    icon: str
    description: str


def desktop_dir() -> Path:
    """The user's real Desktop folder (follows OneDrive / folder redirection)."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", ctypes.c_ubyte * 8)]

            # FOLDERID_Desktop {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
            fid = _GUID(0xB4BFCC3A, 0xDB2C, 0x424C, (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
            out = ctypes.c_wchar_p()
            shell32 = ctypes.WinDLL("shell32")
            ole32 = ctypes.WinDLL("ole32")
            if shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(out)) == 0:
                path = Path(out.value)
                ole32.CoTaskMemFree(out)
                return path
        except Exception:
            pass
    return Path.home() / "Desktop"


def shortcut_filename(profile_name: str) -> str:
    clean = _INVALID_FILENAME.sub(" ", profile_name).strip(" .") or "Perfil"
    return f"{clean} - EasySMX D10.lnk"


def build_shortcut_spec(
    profile_id: str,
    profile_name: str,
    *,
    desktop: Optional[Path] = None,
    frozen: Optional[bool] = None,
    executable: Optional[str] = None,
    project_root: Optional[Path] = None,
) -> ShortcutSpec:
    frozen = getattr(sys, "frozen", False) if frozen is None else frozen
    exe = executable or sys.executable
    root = project_root or Path(__file__).resolve().parents[1]
    path = (desktop or desktop_dir()) / shortcut_filename(profile_name)
    description = f"Activa el perfil «{profile_name}» en el EasySMX D10"
    if frozen:
        return ShortcutSpec(path, exe, f'--apply-profile "{profile_id}"', str(Path(exe).parent), f"{exe},0", description)
    pythonw = Path(exe).with_name("pythonw.exe")
    target = str(pythonw if pythonw.is_file() else Path(exe))
    return ShortcutSpec(
        path,
        target,
        f'-m d10_configurator.main --apply-profile "{profile_id}"',
        str(root),
        str(root / "assets" / "icon.ico"),
        description,
    )


_PS_CREATE_LNK = (
    "$ErrorActionPreference='Stop';"
    "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:D10_LNK_PATH);"
    "$s.TargetPath=$env:D10_LNK_TARGET;$s.Arguments=$env:D10_LNK_ARGS;"
    "$s.WorkingDirectory=$env:D10_LNK_WORKDIR;$s.IconLocation=$env:D10_LNK_ICON;"
    "$s.Description=$env:D10_LNK_DESC;$s.Save()"
)


def create_shortcut(spec: ShortcutSpec) -> Path:
    """Write the .lnk through WScript.Shell; values travel as env vars (no command injection)."""
    if os.name != "nt":
        raise OSError("Los accesos directos solo están disponibles en Windows.")
    env = dict(os.environ)
    env.update(
        D10_LNK_PATH=str(spec.path),
        D10_LNK_TARGET=spec.target,
        D10_LNK_ARGS=spec.arguments,
        D10_LNK_WORKDIR=spec.working_dir,
        D10_LNK_ICON=spec.icon,
        D10_LNK_DESC=spec.description,
    )
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS_CREATE_LNK],
        env=env, check=True, capture_output=True, timeout=30, creationflags=flags,
    )
    if not spec.path.is_file():
        raise OSError("No se pudo crear el acceso directo.")
    return spec.path
