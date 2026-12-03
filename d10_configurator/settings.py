"""Small persistent app settings (JSON next to backups/logs in %APPDATA%)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any, Dict, Optional

LANGUAGES = ("es", "en")
UI_MODES = ("simple", "advanced")

DEFAULTS: Dict[str, Any] = {
    "update_check": True,
    "language": None,  # None -> follow the Windows / browser language
    "ui_mode": "simple",  # simple interface by default; "advanced" shows every technical control
    "last_update_check": 0.0,
    "latest_release": None,
    "active_profile_id": None,  # last profile activated from the library (hint for detection)
    "templates_seeded": False,  # starter profiles are created once, on the first run
    "onboarding_done": False,  # first-run guide shown until the user finishes it
}


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: Dict[str, Any] = dict(DEFAULTS)
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        if isinstance(raw.get("update_check"), bool):
            self._data["update_check"] = raw["update_check"]
        if raw.get("language") in LANGUAGES:
            self._data["language"] = raw["language"]
        if raw.get("ui_mode") in UI_MODES:
            self._data["ui_mode"] = raw["ui_mode"]
        if isinstance(raw.get("last_update_check"), (int, float)):
            self._data["last_update_check"] = float(raw["last_update_check"])
        if isinstance(raw.get("latest_release"), dict):
            self._data["latest_release"] = raw["latest_release"]
        if isinstance(raw.get("active_profile_id"), str) or raw.get("active_profile_id") is None:
            self._data["active_profile_id"] = raw.get("active_profile_id")
        if isinstance(raw.get("templates_seeded"), bool):
            self._data["templates_seeded"] = raw["templates_seeded"]
        if isinstance(raw.get("onboarding_done"), bool):
            self._data["onboarding_done"] = raw["onboarding_done"]

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, key: str) -> Any:
        with self._lock:
            return self._data.get(key, DEFAULTS.get(key))

    def public(self) -> Dict[str, Any]:
        with self._lock:
            return self._public_locked()

    def _public_locked(self) -> Dict[str, Any]:
        return {
            "update_check": self._data["update_check"],
            "language": self._data["language"],
            "ui_mode": self._data["ui_mode"],
            "onboarding_done": self._data["onboarding_done"],
        }

    def update(self, **changes: Any) -> Dict[str, Any]:
        with self._lock:
            if "update_check" in changes:
                if not isinstance(changes["update_check"], bool):
                    raise ValueError("update_check debe ser true o false")
                self._data["update_check"] = changes["update_check"]
            if "language" in changes:
                lang: Optional[str] = changes["language"]
                if lang is not None and lang not in LANGUAGES:
                    raise ValueError("Idioma no soportado")
                self._data["language"] = lang
            if "ui_mode" in changes:
                if changes["ui_mode"] not in UI_MODES:
                    raise ValueError("Modo de interfaz no soportado")
                self._data["ui_mode"] = changes["ui_mode"]
            if "last_update_check" in changes:
                self._data["last_update_check"] = float(changes["last_update_check"])
            if "latest_release" in changes:
                self._data["latest_release"] = changes["latest_release"]
            if "active_profile_id" in changes:
                value = changes["active_profile_id"]
                self._data["active_profile_id"] = value if isinstance(value, str) else None
            if "templates_seeded" in changes:
                self._data["templates_seeded"] = bool(changes["templates_seeded"])
            if "onboarding_done" in changes:
                if not isinstance(changes["onboarding_done"], bool):
                    raise ValueError("onboarding_done debe ser true o false")
                self._data["onboarding_done"] = changes["onboarding_done"]
            try:
                self._save_locked()
            except OSError:
                pass
            return self._public_locked()
