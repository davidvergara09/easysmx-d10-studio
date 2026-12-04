# EasySMX D10 Studio

<p align="center">
  <strong>Unofficial Open-Source Desktop Configurator for the EasySMX D10 Controller</strong>
</p>

<p align="center">
  <a href="https://github.com/davidvergara09/easysmx-d10-studio/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/davidvergara09/easysmx-d10-studio?label=Download"></a>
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

## Screenshots

<p align="center">
  <img src="docs/screenshots/profiles.png" alt="My profiles: activate a profile on the controller in one click" width="98%">
</p>
<p align="center">
  <img src="docs/screenshots/home.png" alt="Overview with live controller preview" width="49%">
  <img src="docs/screenshots/buttons.png" alt="Back paddles, remaps, combos and macros" width="49%">
  <img src="docs/screenshots/sticks.png" alt="Stick and trigger deadzones and response curves" width="49%">
  <img src="docs/screenshots/rgb.png" alt="RGB lighting studio" width="49%">
</p>
<p align="center"><sub>Captured in <code>--demo</code> mode, simple interface. Spanish and English are available (follows the Windows language), and an advanced mode shows every technical option.</sub></p>

---

## Features

| Area | Capabilities |
| :--- | :--- |
| **Back Paddles (`M1` / `M2`) & Remaps** | Map standard face/shoulder/stick/d-pad buttons, create **simultaneous button combos**, or record **multi-step timed macros** (per-step hold & delay in ms, Hold or Toggle trigger mode). |
| **Firmware-Calibrated RGB Studio** | Live preview calibrated to the D10 hardware's 10 ms SPI engine (`0x135c8` / `0x13a34`):<br>• **Solid (`Fijo`):** Uniform custom color across all 14 LEDs.<br>• **Breathing (`Respiración`):** Smooth linear pulse (`6.0s` at `0%` → `2.0s` at `100%`).<br>• **Rainbow (`Arcoíris`):** Whole-controller uniform solid cycle across 6 RGB vertices (`18.0s` at `0%` → `6.0s` at `100%`).<br>• **Waterfall (`Cascada`):** Mirrored 7-step symmetric rainbow wave (`13.2s` at `0%` → `1.2s` at `100%`). |
| **TMR Sticks & Hall Triggers** | Inner deadzones, outer limits, interactive 2-point response curves (`P1` / `P2`), independent X/Y inversion, live stick ring telemetry overlay, and quick **Linear / FPS** presets. |
| **Vibration, Turbo & 6-Axis IMU** | Independent Left/Right rumble sliders with instant RAM test, per-button Turbo mode (`Hold` / `Auto`) & rate (`1–50 Hz`), plus real-time `AX..GZ` bars and calibrated tilt horizon bubble. |
| **Profiles & Hot-Plug Mode Switching** | **My profiles**: activate a profile (*Normal*, *Competitive FPS*, *Racing*, *Platformer* or your own) in one click and it is stored on the controller, with undo, rename, duplicate and share as a file. A **desktop shortcut** per profile switches it without opening the app. **Apply to RAM** (only the settings that changed are sent), **Save to Flash** (persists in wired, wireless, and **X-Input** modes), automatic backups, JSON Export/Import, Factory Reset, and automatic **X-Input ↔ D-Input** reconnect preserving unsaved edits. |
| **App** | **Simple mode** by default (one *Save to controller* button, no technical jargon) and an **advanced mode** with every option; Spanish / English interface, optional once-a-day update notice (checks GitHub's public releases page only), single-instance window that remembers its size. |

---

## Requirements

- **OS:** Windows 10 or Windows 11 (uses native Win32 `setupapi` / `hid` / `kernel32` overlapped I/O via `ctypes`)
- **Python:** 3.10 or newer
- **UI Runtime:** built-in **Microsoft Edge** (`--app` window with the interactive SVG controller preview). If Edge is
  missing, the app opens in your default browser instead. No third-party Python packages are needed to run it.
- **Connection:** EasySMX D10 connected over **USB cable** in **D-Input** mode. Wireless configuration is not possible
  (see [Wireless, Bluetooth and firmware](#wireless-bluetooth-and-firmware)), but settings saved to Flash apply wirelessly too.

---

## Quick Start

### Option A: Download Portable `.exe` (No Python required)
1. Download `EasySMX-D10-Studio-vX.Y.Z-win64.zip` from the **[latest release](https://github.com/davidvergara09/easysmx-d10-studio/releases/latest)**.
2. Extract it and double-click `EasySMX D10 Studio.exe`.
3. Connect the controller over USB and switch it to **D-Input** (see step 2 below).

> [!NOTE]
> The executable is not code-signed yet, so Windows SmartScreen may show *"Windows protected your PC"*.
> Click **More info → Run anyway**. To check that your download is the official build, compare its hash
> with `SHA256SUMS.txt` from the same release:
> ```powershell
> Get-FileHash .\EasySMX-D10-Studio-vX.Y.Z-win64.zip -Algorithm SHA256
> ```

Every release lists its changes in the [CHANGELOG](CHANGELOG.md).

### Option B: Run from Source (Python 3.10+)
### 1. Clone and install dependencies
```powershell
git clone https://github.com/davidvergara09/easysmx-d10-studio.git
cd easysmx-d10-studio
```

No `pip install` is needed to run from source (standard library only).

### 2. Switch your controller to D-Input mode
The configuration HID interface (`MI_02`, `VID_11C0 & PID_5505`) is only exposed in **D-Input** mode:
1. Connect the EasySMX D10 via USB.
2. Switch it to **D-Input** (hold `Select + Start` for ~2 seconds, or use the physical rear mode switch depending on your setup).
3. Launch **EasySMX D10 Studio**.
4. Configure your buttons, macros, sticks, or RGB and click **Guardar en el mando** (`Save to controller`; called *Save to Flash* in advanced mode).
5. When you switch back to **X-Input** (`VID_045E & PID_028E`) for PC games, **all your Flash settings stay active in firmware**.

### 3. Launch the app
- **Easiest on Windows:** Double-click `EasySMX D10 Configurator.bat`
- **From terminal (Web UI via Edge App shell):**
  ```powershell
  python -m d10_configurator.main
  ```

### 4. Switch profiles without opening the app
In **Mis perfiles**, use **Acceso directo** (*Desktop shortcut*) on a profile. Double-clicking that shortcut, with the
controller connected by cable in D-Input, activates the profile in the background and shows a Windows notification.
The same works from a terminal or your own scripts:

```powershell
& "EasySMX D10 Studio.exe" --apply-profile "FPS competitivo"
```

Exit codes: `0` done, `2` controller not found, `3` Studio is open (activate it from the app instead),
`4` profile not found, `5` activation failed. If you move the `.exe`, create the shortcut again.

---

## Wireless, Bluetooth and firmware

**Can I configure the controller over the 2.4 GHz receiver or Bluetooth?** No. Configure it over the USB cable in
D-Input mode and press **Save to Flash**: the settings are stored in the controller and stay active over the
receiver, Bluetooth and X-Input.

This was checked with read-only HID scans and a static analysis of the official updaters (never executed). The
configuration channel only exists on the cable:

| Connection | Shows up on Windows as | Configuration channel |
| :--- | :--- | :--- |
| USB cable, D-Input | `VID_11C0 & PID_5505` + vendor interface `MI_02` (UsagePage `0xFFA0`, 64-byte reports) | **Yes** (used by this app) |
| USB cable, X-Input | Xbox 360 controller (`045E:028E`) | No |
| Receiver, D-Input | `VID_2345 & PID_E06A`: gamepad + system/consumer keys, no output or feature reports | No |
| Receiver, X-Input | Xbox 360 controller (`045E:028E`) | No |
| Bluetooth direct to the PC | Xbox Wireless Controller (`045E:02E0`): gamepad only, no output or feature reports | No |

The controller uses a JieLi AC695X chip (firmware `G560652`, shown as `HW/FW 56.06.52` in the app) and the receiver is a
JieLi Bluetooth dongle (firmware `G760129`). Adding wireless configuration would require modified firmware for the
receiver and probably the controller, which this project will not do (brick risk, encrypted vendor firmware).

**Updating the firmware with the official EasySMX tool** (not part of this project; use it at your own risk):

| Device | How to enter update mode |
| :--- | :--- |
| Controller | Connect it over USB, then hold **HOME + X + Y** for 3 seconds |
| Receiver (BT dongle) | Plug it into the PC, then hold its **pairing button** for 5 seconds |

The official updaters flash the chip as a USB storage device using JieLi's update protocol. EasySMX D10 Studio never
sends firmware or bootloader commands (`CMD 0x53 / 0x11` is hard-blocked).

**Can the controller store several profiles and switch with a button combo?** No. The D10 keeps a single profile in
Flash. Read-only tests on firmware `56.06.52`: the status report's profile byte is always `1`, the full configuration
read only answers to one selector (two values that return identical data), the other reads ignore their index, and
holding HOME with LB/RB, the D-pad, M1/M2, Select or Start (or M1 + M2) changed nothing while the configuration was
being polled. To switch profiles, connect the cable and use **Mis perfiles** or a desktop shortcut; the profile you
activate then stays on the controller for wireless play.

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

```powershell
python -m pip install -r requirements-dev.txt
python scripts/build_exe.py
```

This produces `dist/EasySMX D10 Studio.exe` with the app icon and Windows version metadata taken from
`__version__` in `d10_configurator/__init__.py` — the exact same command the release workflow runs.

### Publishing a release (maintainers)
1. Bump `__version__` in `d10_configurator/__init__.py`.
2. Move the `[Unreleased]` notes in [CHANGELOG.md](CHANGELOG.md) under a new `## [X.Y.Z] - YYYY-MM-DD` heading.
3. Commit, then `git tag vX.Y.Z && git push origin main vX.Y.Z`.

The [Release workflow](.github/workflows/release.yml) refuses tags that do not match `__version__` or have no
changelog section, runs the tests, builds the `.exe`, and publishes the `.zip` plus `SHA256SUMS.txt` with the
changelog section as release notes.

---

## Project Architecture

```text
easysmx-d10-studio/
├── EasySMX D10 Configurator.bat     # Windows launcher (pythonw / python)
├── requirements.txt                 # Runtime dependencies (none: standard library only)
├── requirements-dev.txt             # Build tools (PyInstaller) and Pillow for the icon script
├── CHANGELOG.md                     # Release notes (published automatically per tag)
├── assets/icon.ico                  # App icon (regenerate with scripts/make_icon.py)
├── scripts/
│   ├── build_exe.py                 # PyInstaller build with icon + version metadata
│   ├── release_notes.py             # Extracts a version's notes from CHANGELOG.md
│   └── make_icon.py                 # Renders assets/icon.ico and the window favicon
├── d10_configurator/
│   ├── __init__.py                  # Single source of truth for the app version
│   ├── main.py                      # Entry point (--demo flags)
│   ├── desktop.py                   # Edge App window launcher, single instance, browser fallback
│   ├── server.py                    # Local HTTP/1.1 API server & state manager
│   ├── session.py                   # Thread-safe MI_02 lifecycle, 500Hz telemetry & hot-plug
│   ├── hid_win32.py                 # Pure ctypes Win32 SetupAPI/HID transport + OTA block
│   ├── protocol.py                  # D10 binary codecs, encoders/decoders & SafetyError guard
│   ├── verify.py                    # Post-write RAM readback verification before Flash commits
│   ├── recorder.py                  # Button calibration & live macro recorder from telemetry
│   ├── demo.py                      # Simulated D10 transport for --demo mode and tests
│   ├── library.py                   # Named profile library (JSON files in %APPDATA%)
│   ├── templates.py                 # Starter profiles (Normal, Competitive FPS, Racing, Platformer)
│   ├── quickapply.py                # --apply-profile (headless, for desktop shortcuts) + .lnk creation
│   ├── settings.py                  # Persistent app settings (language, update check)
│   ├── updates.py                   # Once-a-day check of the latest GitHub release
│   └── web_ui/                      # Interactive SVG Web UI (HTML/CSS/JS, i18n.js = ES/EN strings)
└── tests/
    ├── test_protocol.py             # Wire layout, OTA block, encoders/decoders & RGB math
    ├── test_server.py               # HTTP API state/draft/flash roundtrip tests
    ├── test_session.py              # X-Input <-> D-Input hot-plug & reconnect tests
    ├── test_verify.py               # RAM readback verification & Flash guard
    ├── test_recorder.py             # Calibration & macro recorder
    ├── test_demo.py                 # End-to-end demo-mode flows
    ├── test_desktop.py              # Window lifecycle, Edge profile, single instance, SSE
    ├── test_web_ui.py               # Diagram/catalog consistency, RGB timings, translation coverage
    ├── test_diff_apply.py           # Only changed settings are written to the controller
    ├── test_library.py              # Profile library storage and endpoints
    ├── test_profiles2.py            # One-click activation, Flash wear guard, undo, detection
    ├── test_quickapply.py           # Headless activation exit codes, shortcut spec and real .lnk
    ├── test_updates.py              # Update check scheduling and settings
    └── test_release.py              # Changelog / version / build metadata sync
```

---

## Contributing

Bug reports and ideas are welcome through the [issue forms](https://github.com/davidvergara09/easysmx-d10-studio/issues/new/choose).
For bugs, please paste the app diagnostics (**Vibración, Turbo e IMU → Copiar diagnóstico**); they are scrubbed of
user folders and session tokens.

---

## License

Released under the [MIT License](LICENSE).
