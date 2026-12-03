"""Headless profile activation (desktop shortcuts) and shortcut creation."""

from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from d10_configurator.hid_win32 import DevicePresence  # noqa: E402
from d10_configurator.protocol import CMD_SAVE_FLASH  # noqa: E402
from d10_configurator.quickapply import (  # noqa: E402
    EXIT_APP_RUNNING,
    EXIT_NO_CONTROLLER,
    EXIT_NO_PROFILE,
    EXIT_OK,
    build_shortcut_spec,
    create_shortcut,
    find_profile_id,
    message,
    run_apply_profile,
    shortcut_filename,
)
from d10_configurator.server import StudioStateManager  # noqa: E402
from d10_configurator.session import ControllerSession  # noqa: E402
from test_session import FakeHotplugTransport  # noqa: E402


class _Lock:
    def __init__(self, free: bool = True) -> None:
        self.free = free
        self.released = False

    def acquire(self) -> bool:
        return self.free

    def release(self) -> None:
        self.released = True


class HeadlessApplyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.mode = "dinput"
        self.transports: list[FakeHotplugTransport] = []
        self.notes: list[tuple] = []
        # Seed the starter profiles once, like the GUI does on first run.
        mgr = self._make_state()
        mgr.list_profiles()
        mgr.stop()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_state(self) -> StudioStateManager:
        def make_tr(path: str) -> FakeHotplugTransport:
            tr = FakeHotplugTransport(path)
            self.transports.append(tr)
            return tr

        def scan() -> DevicePresence:
            if self.mode == "dinput":
                return DevicePresence(mode="dinput", mi02_path="fake", usb_instances=["D10"])
            return DevicePresence(mode="disconnected")

        return StudioStateManager(
            session=ControllerSession(scan_fn=scan, transport_factory=make_tr, backups_dir=self.root / "backups"),
            logs_dir=self.root / "logs",
        )

    def _run(self, ref: str, lock: _Lock | None = None) -> int:
        return run_apply_profile(
            ref,
            state_factory=self._make_state,
            lock_factory=lambda: lock or _Lock(),
            notifier=lambda title, text, error=False: self.notes.append((text, error)),
            lang="es",
        )

    def test_activates_by_name_and_saves_to_flash(self) -> None:
        lock = _Lock()
        self.assertEqual(self._run("fps competitivo", lock), EXIT_OK)
        self.assertTrue(lock.released)
        self.assertIn(CMD_SAVE_FLASH, [p[2] for p in self.transports[-1].tx_packets])
        self.assertEqual(self.notes[-1], ("«FPS competitivo» activado y guardado en el mando.", False))
        tr = self.transports[-1]
        self.assertEqual(tr.ram_profile.left_trigger.max_limit, 35)
        self.assertEqual(tr.flash_store.load(tr.flash_bank_key).left_trigger.max_limit, 35)

    def test_refuses_while_studio_is_open(self) -> None:
        self.assertEqual(self._run("Carreras", _Lock(free=False)), EXIT_APP_RUNNING)
        self.assertTrue(self.notes[-1][1])
        self.assertEqual(self.transports, [], "must not touch the controller while the app owns it")

    def test_unknown_profile(self) -> None:
        self.assertEqual(self._run("No existe"), EXIT_NO_PROFILE)
        self.assertIn("No existe el perfil", self.notes[-1][0])

    def test_controller_missing(self) -> None:
        self.mode = "disconnected"
        self.assertEqual(self._run("Carreras"), EXIT_NO_CONTROLLER)
        self.assertIn("No se encuentra el mando", self.notes[-1][0])

    def test_english_messages_translate_template_names(self) -> None:
        self.assertEqual(message("en", "ok", name="Carreras"), "“Racing” activated and saved on the controller.")


class ShortcutTests(unittest.TestCase):
    def test_lookup_by_id_then_name(self) -> None:
        class Lib:
            def list(self):
                return [{"id": "fps-1a2b3c4d", "name": "FPS competitivo"}]

        self.assertEqual(find_profile_id(Lib(), "fps-1a2b3c4d")["name"], "FPS competitivo")
        self.assertEqual(find_profile_id(Lib(), "  FPS   COMPETITIVO ")["id"], "fps-1a2b3c4d")
        self.assertIsNone(find_profile_id(Lib(), "otro"))

    def test_filename_is_sanitized(self) -> None:
        self.assertEqual(shortcut_filename('a/b:c*?"<>|'), "a b c - EasySMX D10.lnk")
        self.assertEqual(shortcut_filename("..."), "Perfil - EasySMX D10.lnk")

    def test_spec_for_exe_and_source(self) -> None:
        exe = build_shortcut_spec("fps-1a2b3c4d", "FPS", desktop=pathlib.Path("D:/x"), frozen=True,
                                  executable=r"C:\Apps\EasySMX D10 Studio.exe")
        self.assertEqual(exe.target, r"C:\Apps\EasySMX D10 Studio.exe")
        self.assertEqual(exe.arguments, '--apply-profile "fps-1a2b3c4d"')
        self.assertTrue(exe.icon.endswith(",0"))
        src = build_shortcut_spec("fps-1a2b3c4d", "FPS", desktop=pathlib.Path("D:/x"), frozen=False,
                                  project_root=pathlib.Path("C:/repo"))
        self.assertIn("-m d10_configurator.main --apply-profile", src.arguments)
        self.assertEqual(src.working_dir, str(pathlib.Path("C:/repo")))

    @unittest.skipUnless(os.name == "nt", "Windows shortcuts")
    def test_creates_a_real_lnk_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            spec = build_shortcut_spec("fps-1a2b3c4d", "FPS «pro» & más", desktop=pathlib.Path(tmp))
            path = create_shortcut(spec)
            self.assertTrue(path.is_file())
            self.assertEqual(path.name, "FPS «pro» & más - EasySMX D10.lnk")
            self.assertGreater(path.stat().st_size, 100)


if __name__ == "__main__":
    unittest.main()
