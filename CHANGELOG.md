# Changelog

All notable changes to EasySMX D10 Studio are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). The release workflow publishes the section that matches
the pushed tag as the GitHub Release notes, so every release needs an entry here.

## [Unreleased]

### Documentation
- README: the D10 stores a single profile in Flash, with no onboard slots or button combo to switch them
  (read-only tests on firmware 56.06.52). The desktop-shortcut step now sits under Quick Start.

## [1.5.0] - 2026-12-03

### Added
- **Desktop shortcut per profile** (*Acceso directo* on each profile card): double-click it with the controller
  connected and the profile is activated in the background (same verification and Flash save as the app),
  with a Windows notification. Also available as `--apply-profile "<name or id>"` for scripts, with exit codes.
- **Getting-started guide** on the first launch: connect by cable, switch to D-Input (with live status) and
  activate a profile. It can be reopened from App settings.

## [1.4.0] - 2026-12-03

### Added
- **My profiles** tab (the start screen in simple mode): profile cards with one-click **Activate**, which
  writes the profile, verifies the readback and stores it on the controller. The app shows which profile the
  controller currently has (or "custom settings").
- Four starter profiles created on the first run: **Normal**, **Competitive FPS** (short trigger travel,
  precise sticks, back paddles for jump/crouch), **Racing** (full trigger travel, linear steering) and
  **Platformer** (agile sticks). Each has its own light colour so you can tell them apart.
- **Undo** right after activating (toast button or "Undo last change"), plus rename, duplicate, delete,
  export and import of profile files with their name and icon. New profiles can start from the current
  settings or from a template, with an emoji icon.
- **Edit** a profile: it opens in the editor and **Save to controller** also updates that profile.

### Changed
- Saving no longer rewrites the controller's Flash memory when it already holds exactly those settings
  (tracked per connection, so after reconnecting the first save always writes).

### Fixed
- Requests rejected by the local server (e.g. missing session token) could surface as a "connection reset"
  instead of the actual error on Windows, because the request body was not read before replying.

## [1.3.0] - 2026-12-01

### Added
- **Simple mode** (new default): a cleaner interface without technical details — no anti-brick badge,
  HID scanner, USB/interface info, IMU raw data, curve point numbers or verification field lists. One
  **Save to controller** button applies, verifies and stores the settings; **Try without saving** tests
  them first. Turbo speed is picked as Slow / Normal / Fast / Very fast.
- **Advanced mode** keeps every option from 1.2. Switch from the sidebar button or **App settings → Interface**;
  the choice is remembered.
- Simple-mode shortcuts in App settings: restore a backup, copy diagnostics and factory reset; the profile
  library can import and export profile files.
- README section **Wireless, Bluetooth and firmware**: how the controller shows up on Windows in each mode,
  why configuration only works over the USB cable (settings saved to Flash still apply wirelessly), and how to
  enter update mode for the official EasySMX firmware tool.

### Changed
- CI uses `actions/checkout@v7` and `actions/setup-python@v7`.
- Friendlier wording: plain-language status ("Saved on the controller", "You have unsaved changes"), clearer
  error when the controller isn't found, and simple-mode error messages without technical details.

## [1.2.0] - 2026-12-01

### Added
- English interface: the app follows the Windows language and can be switched between Spanish and
  English in **Rumble, Turbo & IMU → App settings** (*Vibración, Turbo e IMU → Ajustes de la aplicación*).
- Named profile library (**Perfiles** button): save the current draft under a name, load or delete it later.
- Optional update notice: once a day the app checks GitHub's public releases page and shows a banner
  when a newer version exists. Can be turned off; no personal data is sent.

### Changed
- **Apply to RAM** reads the controller first and only sends the settings that changed (a few
  commands instead of ~45), and the toast says how many changes were sent. Reading the live state
  also catches changes made with on-controller button combos.
- The app no longer needs any third-party Python package to run; Pillow and PyInstaller moved to
  `requirements-dev.txt`, so the `.exe` no longer bundles Tkinter or Pillow.

### Removed
- The old Tkinter fallback interface (`--tk`), which lacked verification, backups, calibration and the
  macro recorder. If Microsoft Edge is missing, the app now opens in the default browser.

## [1.1.3] - 2026-12-01

### Added
- Application icon, window favicon and Windows version metadata in the `.exe`
  (Properties → Details now shows the product name and version).
- `SHA256SUMS.txt` attached to every release so downloads can be verified.
- Bug report / feature request issue forms, a pull request template and Dependabot (GitHub Actions and pip).
- Screenshots and a SmartScreen / checksum guide in the README.
- The UI honours the Windows "reduce animations" setting (`prefers-reduced-motion`).

### Changed
- Release notes are now generated from this changelog instead of a fixed text.
- CI uses `actions/checkout@v5` and `actions/setup-python@v6` (Node.js 24).

## [1.1.2] - 2026-12-01

First public release of the 1.1 line (`v1.1.0` and `v1.1.1` were never published).

### Added
- `--demo` mode: full UI with a simulated controller, no HID access.
- Button calibration and a live macro recorder driven by controller telemetry.
- RAM readback verification before every Flash save, with an explicit "force" option.
- Automatic profile backups, diagnostics export and a read-only HID interface scanner.
- Warning before closing the window with changes not saved to Flash.
- Single instance: launching the app again focuses the existing window.

### Changed
- Live telemetry is pushed over Server-Sent Events instead of ~60 HTTP requests per second.
- The Edge window uses a persistent profile in `%LOCALAPPDATA%` and remembers its size;
  leftover temporary profiles from older versions are cleaned from `%TEMP%`.

### Fixed
- Clicking Select, Start or the D-pad in the controller diagram edited button A instead.
- The backend could shut down while the window was minimized for a long time.
- Recorded chords (e.g. A+B) were split into separate macro steps on Windows builds made with
  Python < 3.13 (15.6 ms clock resolution).
- Win32 HID errors are read reliably (`use_last_error`), avoiding false disconnects.

## [1.0.2] - 2026-11-28

### Fixed
- Mirrored M1/M2 layout in the rear controller view.
- Stricter input validation on the local API.

## [1.0.1] - 2026-11-28

### Fixed
- M1/M2 button mapping could fail because of a missing integer conversion in the Web UI.

## [1.0.0] - 2026-11-28

### Added
- First release: back paddle remaps, chords and macros, RGB modes, stick and trigger curves,
  rumble, turbo, IMU view, RAM apply / Flash save, JSON import/export and factory reset over USB
  in D-Input mode.
- Automated Windows release workflow.

### Fixed
- Edge sign-in popup when opening the app window.

[Unreleased]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.5.0...HEAD
[1.5.0]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.1.3...v1.2.0
[1.1.3]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.1.2...v1.1.3
[1.1.2]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.0.2...v1.1.2
[1.0.2]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/davidvergara09/easysmx-d10-studio/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/davidvergara09/easysmx-d10-studio/releases/tag/v1.0.0
