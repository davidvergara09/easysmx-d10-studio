# EasySMX D10 Studio

<p align="center">
  <strong>Unofficial Open-Source Desktop Configurator for the EasySMX D10 Controller</strong>
</p>

<p align="center">
  <a href="https://github.com/davidvergara09/easysmx-d10-studio/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/davidvergara09/easysmx-d10-studio/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Platform: Windows 10/11" src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D4?logo=windows">
  <img alt="Python: 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="Safety: Anti-Brick Guard Active" src="https://img.shields.io/badge/Anti--Brick-OTA%200x53%200x11%20Blocked-10B981">
  <img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-slate">
</p>

---

**EasySMX D10 Studio** is an open-source Windows configurator built via USB HID protocol reverse engineering (`VID_11C0 & PID_5505`, `MI_02`, `UsagePage 0xFFA0`) so you can configure back paddles, macros, RGB lighting, stick/trigger curves, rumble, and turbo without relying on controller button combinations.

> [!IMPORTANT]
> **Unofficial Community Tool & Anti-Brick Guarantee**
> - This project is **not affiliated with EasySMX**.
> - Bootloader / firmware OTA packets (`CMD 0x53`, subcommand `0x11`) are **hard-blocked** at both the protocol encoder (`protocol.py`) and the Win32 HID transport (`hid_win32.py`). This tool only writes RAM configuration and triggers normal Flash profile saves (`CMD 0x34`).
> - Official OEM `.exe` firmware updaters are **not** included in this repository. If needed, update your controller and receiver firmware first from EasySMX's official support page.

---

## Features

| Area | Capabilities |
| :--- | :--- |
| **Back Paddles (`M1` / `M2`) & Remaps** | Map standard face/shoulder/stick/d-pad buttons, create **simultaneous button combos**, or record **multi-step timed macros** (per-step hold & delay in ms, Hold or Toggle trigger mode). |
| **Firmware-Calibrated RGB Studio** | Live preview calibrated to the D10 hardware's 10 ms SPI engine (`0x135c8` / `0x13a34`):<br>• **Solid (`Fijo`):** Uniform custom color across all 14 LEDs.<br>• **Breathing (`Respiración`):** Smooth linear pulse (`6.0s` at `0%` → `2.0s` at `100%`).<br>• **Rainbow (`Arcoíris`):** Whole-controller uniform solid cycle across 6 RGB vertices (`18.0s` at `0%` → `6.0s` at `100%`).<br>• **Waterfall (`Cascada`):** Mirrored 7-step symmetric rainbow wave (`13.2s` at `0%` → `1.2s` at `100%`). |
| **TMR Sticks & Hall Triggers** | Inner deadzones, outer limits, interactive 2-point response curves (`P1` / `P2`), independent X/Y inversion, live stick ring telemetry overlay, and quick **Linear / FPS** presets. |
| **Vibration, Turbo & 6-Axis IMU** | Independent Left/Right rumble sliders with instant RAM test, per-button Turbo mode (`Hold` / `Auto`) & rate (`1–50 Hz`), plus real-time `AX..GZ` bars and calibrated tilt horizon bubble. |
| **Profiles & Hot-Plug Mode Switching** | **Apply to RAM** (live testing), **Save to Flash** (persists in wired, wireless, and **X-Input** modes), JSON Export/Import, Factory Reset, and automatic **X-Input ↔ D-Input** reconnect preserving unsaved edits. |

---

## Requirements

- **OS:** Windows 10 or Windows 11 (uses native Win32 `setupapi` / `hid` / `kernel32` overlapped I/O via `ctypes`)
- **Python:** 3.10 or newer
- **UI Runtime:**
  - **Primary UI:** Built-in **Microsoft Edge** (`--app` shell with interactive SVG controller preview — zero extra browser packages required).
  - **Fallback UI / Tests:** **Pillow** (`pillow>=10.0.0`) for `--tk` mode and unit tests.
- **Connection:** EasySMX D10 connected over **USB cable** in **D-Input** mode.

---

## Quick Start

### Option A: Download Portable `.exe` (No Python required)
1. Download the latest `EasySMX-D10-Studio-win64.zip` from **[Releases](https://github.com/davidvergara09/easysmx-d10-studio/releases)**.
2. Extract it and double-click `EasySMX D10 Studio.exe`.

### Option B: Run from Source (Python 3.10+)
### 1. Clone and install dependencies
```powershell
git clone https://github.com/davidvergara09/easysmx-d10-studio.git
cd easysmx-d10-studio
python -m pip install -r requirements.txt
```

### 2. Switch your controller to D-Input mode
The configuration HID interface (`MI_02`, `VID_11C0 & PID_5505`) is only exposed in **D-Input** mode:
1. Connect the EasySMX D10 via USB.
2. Switch it to **D-Input** (hold `Select + Start` for ~2 seconds, or use the physical rear mode switch depending on your setup).
3. Launch **EasySMX D10 Studio**.
4. Configure your buttons, macros, sticks, or RGB and click **Guardar en Flash (Permanente)** (`Save to Flash`).
5. When you switch back to **X-Input** (`VID_045E & PID_028E`) for PC games, **all your Flash settings stay active in firmware**.

### 3. Launch the app
- **Easiest on Windows:** Double-click `EasySMX D10 Configurator.bat`
- **From terminal (Web UI via Edge App shell):**
  ```powershell
  python -m d10_configurator.main
  ```
- **Classic Tkinter fallback UI:**
  ```powershell
  python -m d10_configurator.main --tk
  ```

---

## Running Tests

```powershell
python -m unittest discover -s tests -v
```

---

## Try It Without a Controller (Demo Mode)

Launch the full UI with simulated ~60 Hz telemetry, in-memory RAM/Flash state and throwaway temp folders (no real HID device is touched):

```powershell
python -m d10_configurator.main --demo
```

To exercise the automatic RAM *rollback* path, simulate a communication failure on write packet `N`:

```powershell
python -m d10_configurator.main --demo --demo-fail-after 15
```

---

## Building a Standalone `.exe` (Optional)

If you want to distribute a portable Windows executable via GitHub Releases so users do not need Python installed:

```powershell
python -m pip install pyinstaller pillow
python -m PyInstaller --noconfirm --onefile --windowed --name "EasySMX D10 Studio" --paths . --add-data "d10_configurator/web_ui;d10_configurator/web_ui" d10_configurator/main.py
```

The resulting binary will be created at `dist/EasySMX D10 Studio.exe`.
Pushing a version tag (`git tag v1.1.0 && git push origin v1.1.0`, matching `__version__` in `d10_configurator/__init__.py`) also runs the [Release workflow](.github/workflows/release.yml) to build and publish the `.zip` automatically on GitHub.

---

## Project Architecture

```text
easysmx-d10-studio/
├── EasySMX D10 Configurator.bat     # Windows launcher (pythonw / python)
├── requirements.txt                 # Python dependency (Pillow)
├── d10_configurator/
│   ├── __init__.py                  # Single source of truth for the app version
│   ├── main.py                      # Entry point (--tk / --demo flags)
│   ├── desktop.py                   # Edge App shell launcher + Tkinter fallback
│   ├── server.py                    # Local HTTP/1.1 API server & state manager
│   ├── session.py                   # Thread-safe MI_02 lifecycle, 500Hz telemetry & hot-plug
│   ├── hid_win32.py                 # Pure ctypes Win32 SetupAPI/HID transport + OTA block
│   ├── protocol.py                  # D10 binary codecs, encoders/decoders & SafetyError guard
│   ├── verify.py                    # Post-write RAM readback verification before Flash commits
│   ├── recorder.py                  # Button calibration & live macro recorder from telemetry
│   ├── demo.py                      # Simulated D10 transport for --demo mode and tests
│   ├── artwork.py                   # Pillow/Tkinter controller renderer & calibrated LED math
│   ├── widgets.py                   # Tkinter fallback custom widgets & IMU visualizer
│   ├── ui.py                        # Classic Tkinter UI fallback
│   └── web_ui/                      # Modern interactive SVG Web UI (HTML/CSS/JS)
└── tests/
    ├── test_protocol.py             # Wire layout, OTA block, encoders/decoders & RGB math
    ├── test_server.py               # HTTP API state/draft/flash roundtrip tests
    ├── test_session.py              # X-Input <-> D-Input hot-plug & reconnect tests
    ├── test_verify.py               # RAM readback verification & Flash guard
    ├── test_recorder.py             # Calibration & macro recorder
    └── test_demo.py                 # End-to-end demo-mode flows
```

---

## License

Released under the [MIT License](LICENSE).
