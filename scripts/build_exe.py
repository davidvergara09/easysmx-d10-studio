"""Build the portable Windows executable (same command locally and in the release workflow).

    python -m pip install -r requirements.txt pyinstaller
    python scripts/build_exe.py

Produces `dist/EasySMX D10 Studio.exe` with the app icon and Windows version metadata
(Properties -> Details) taken from `d10_configurator.__version__`.
"""

from __future__ import annotations

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
APP_NAME = "EasySMX D10 Studio"
BUILD_DIR = ROOT / "build"
VERSION_FILE = BUILD_DIR / "version_info.txt"
ICON = ROOT / "assets" / "icon.ico"


def read_version() -> str:
    text = (ROOT / "d10_configurator" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"(\d+)\.(\d+)\.(\d+)"', text)
    if not m:
        raise SystemExit("__version__ must look like MAJOR.MINOR.PATCH")
    return ".".join(m.groups())


def version_info_text(version: str) -> str:
    major, minor, patch = (int(p) for p in version.split("."))
    tup = (major, minor, patch, 0)
    strings = {
        "CompanyName": "EasySMX D10 Studio contributors",
        "FileDescription": "Unofficial configurator for the EasySMX D10 controller",
        "FileVersion": version,
        "InternalName": APP_NAME,
        "LegalCopyright": "MIT License",
        "OriginalFilename": f"{APP_NAME}.exe",
        "ProductName": APP_NAME,
        "ProductVersion": version,
    }
    entries = ",\n          ".join(f"StringStruct('{k}', '{v}')" for k, v in strings.items())
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={tup}, prodvers={tup}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
          {entries}
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main() -> int:
    version = read_version()
    BUILD_DIR.mkdir(exist_ok=True)
    VERSION_FILE.write_text(version_info_text(version), encoding="utf-8")
    sep = ";" if sys.platform == "win32" else ":"
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--onefile", "--windowed",
        "--name", APP_NAME,
        "--icon", str(ICON),
        "--version-file", str(VERSION_FILE),
        "--paths", str(ROOT),
        "--add-data", f"{ROOT / 'd10_configurator' / 'web_ui'}{sep}d10_configurator/web_ui",
        str(ROOT / "d10_configurator" / "main.py"),
    ]
    print(f"Building {APP_NAME} v{version}", flush=True)
    return subprocess.call(cmd, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
