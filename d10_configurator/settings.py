"""Small persistent app settings (JSON next to backups/logs in %APPDATA%)."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any, Dict, Optional

LANGUAGES = ("es", "en")

DEFAULTS: Dict[str, Any] = {
    "update_check": True,
    "language": None,  # None -> follow the Windows / browser language
    "last_update_check": 0.0,
    "latest_release": None,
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
        if isinstance(raw.get("last_update_check"), (int, float)):
            self._data["last_update_check"] = float(raw["last_update_check"])
        if isinstance(raw.get("latest_release"), dict):
            self._data["latest_release"] = raw["latest_release"]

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
            return {"update_check": self._data["update_check"], "language": self._data["language"]}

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
            if "last_update_check" in changes:
                self._data["last_update_check"] = float(changes["last_update_check"])
            if "latest_release" in changes:
                self._data["latest_release"] = changes["latest_release"]
            try:
                self._save_locked()
            except OSError:
                pass
            return {"update_check": self._data["update_check"], "language": self._data["language"]}
