"""Named profile library: storage, validation and HTTP endpoints."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from d10_configurator.desktop import create_demo_state  # noqa: E402
from d10_configurator.library import ProfileLibrary, profile_id_for  # noqa: E402
from d10_configurator.protocol import ControllerProfile  # noqa: E402
from d10_configurator.server import StudioHTTPServer  # noqa: E402


class ProfileLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.lib = ProfileLibrary(pathlib.Path(self.tmp.name) / "profiles")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_list_load_delete_roundtrip(self) -> None:
        prof = ControllerProfile()
        prof.rumble.left = 25
        saved = self.lib.save("  FPS   Competitivo ", prof)
        self.assertEqual(saved["name"], "FPS Competitivo")
        items = self.lib.list()
        self.assertEqual([i["name"] for i in items], ["FPS Competitivo"])
        self.assertEqual(self.lib.load(saved["id"]).rumble.left, 25)
        self.lib.delete(saved["id"])
        self.assertEqual(self.lib.list(), [])

    def test_same_name_overwrites_case_insensitively(self) -> None:
        a = self.lib.save("Carreras", ControllerProfile())
        prof = ControllerProfile()
        prof.rumble.right = 5
        b = self.lib.save("CARRERAS", prof)
        self.assertEqual(a["id"], b["id"])
        self.assertEqual(len(self.lib.list()), 1)
        self.assertEqual(self.lib.load(a["id"]).rumble.right, 5)

    def test_accents_and_symbols_get_safe_ids(self) -> None:
        pid = profile_id_for("Acción / Ñandú!")
        self.assertRegex(pid, r"^accion-nandu-[0-9a-f]{8}$")
        self.assertNotEqual(profile_id_for("FPS!"), profile_id_for("FPS?"))

    def test_rejects_bad_names_and_traversal_ids(self) -> None:
        for bad in ("", "   ", "x" * 61, None, 42):
            with self.assertRaises(ValueError):
                self.lib.save(bad, ControllerProfile())
        for bad_id in ("../secret", "..\\x-12345678", "abc", "UPPER-12345678", None):
            with self.assertRaises(ValueError):
                self.lib.load(bad_id)
            with self.assertRaises(ValueError):
                self.lib.delete(bad_id)

    def test_ignores_corrupt_and_foreign_files(self) -> None:
        self.lib.save("Bueno", ControllerProfile())
        (self.lib.directory / "notes.txt").write_text("x", encoding="utf-8")
        (self.lib.directory / "roto-12345678.json").write_text("{nope", encoding="utf-8")
        self.assertEqual([i["name"] for i in self.lib.list()], ["Bueno"])


class ProfileLibraryHttpTests(unittest.TestCase):
    def test_endpoints_require_token_and_load_as_draft(self) -> None:
        state, cleanup = create_demo_state(emit_telemetry=False)
        state.start()
        srv = StudioHTTPServer(state=state, auth_token="lib-token")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        hdrs = {"X-Studio-Token": "lib-token", "Content-Type": "application/json"}

        def post(path: str, payload: dict, headers: dict = hdrs) -> dict:
            req = urllib.request.Request(
                f"{base}{path}", data=json.dumps(payload).encode(), headers=headers, method="POST"
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read())

        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post("/api/profiles/save", {"name": "x", "profile": {}}, {"Content-Type": "application/json"})
            self.assertEqual(ctx.exception.code, 403)
            ctx.exception.close()

            prof = state.snapshot()["profile"]
            prof["rumble"]["left"] = 12
            res = post("/api/profiles/save", {"name": "Mi perfil", "profile": prof})
            pid = res["saved"]["id"]
            self.assertEqual(res["profiles"][0]["name"], "Mi perfil")

            req = urllib.request.Request(f"{base}/api/profiles", headers=hdrs)
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(len(json.loads(resp.read())["profiles"]), 1)

            snap = post("/api/profiles/load", {"id": pid})
            self.assertEqual(snap["profile"]["rumble"]["left"], 12)
            self.assertTrue(snap["dirty_ram"])

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                post("/api/profiles/load", {"id": "../../etc"})
            self.assertEqual(ctx.exception.code, 400)
            ctx.exception.close()

            self.assertEqual(post("/api/profiles/delete", {"id": pid})["profiles"], [])
        finally:
            cleanup()
            srv.shutdown()
            srv.server_close()


class RejectedRequestTests(unittest.TestCase):
    def test_rejected_posts_always_get_their_403_not_a_reset(self) -> None:
        # Regression: the server answered 403 without reading the body, and on Windows the
        # unread bytes made the socket close with RST ("connection reset") instead.
        state, cleanup = create_demo_state(emit_telemetry=False)
        srv = StudioHTTPServer(state=state, auth_token="tok")
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{srv.server_address[1]}/api/profiles/save"
        body = json.dumps({"name": "x", "profile": {"pad": "z" * 300_000}}).encode()
        try:
            for _ in range(15):
                req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(ctx.exception.code, 403)
                ctx.exception.close()
        finally:
            cleanup()
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
