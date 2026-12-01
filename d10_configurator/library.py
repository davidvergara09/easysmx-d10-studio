"""Named profile library stored as JSON files next to the automatic backups."""

from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from typing import Any, Dict, List

from .protocol import ControllerProfile

PROFILE_ID_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{0,47}-[0-9a-f]{8}\Z")
MAX_NAME_LEN = 60
MAX_PROFILES = 200


def normalize_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("El nombre del perfil debe ser texto.")
    clean = " ".join(name.split())
    clean = "".join(ch for ch in clean if unicodedata.category(ch)[0] != "C")
    if not clean:
        raise ValueError("Escribe un nombre para el perfil.")
    if len(clean) > MAX_NAME_LEN:
        raise ValueError(f"El nombre no puede superar {MAX_NAME_LEN} caracteres.")
    return clean


def profile_id_for(name: str) -> str:
    """Stable file id: readable slug + hash of the case-folded name (same name -> same id)."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:40] or "perfil"
    digest = hashlib.sha1(name.casefold().encode("utf-8")).hexdigest()[:8]
    return f"{slug}-{digest}"


class ProfileLibrary:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def _path_for(self, profile_id: Any) -> Path:
        if not isinstance(profile_id, str) or not PROFILE_ID_RE.fullmatch(profile_id):
            raise ValueError("Identificador de perfil inválido.")
        base = self.directory.resolve()
        target = (base / f"{profile_id}.json").resolve()
        if target.parent != base:
            raise ValueError("Ruta de perfil inválida.")
        return target

    def _files(self) -> List[Path]:
        if not self.directory.is_dir():
            return []
        return [
            p
            for p in self.directory.iterdir()
            if p.suffix == ".json"
            and p.is_file()
            and not p.is_symlink()
            and PROFILE_ID_RE.fullmatch(p.stem)
        ]

    def list(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for p in self._files():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(raw, dict):
                continue
            meta = raw.get("studio_meta") if isinstance(raw.get("studio_meta"), dict) else {}
            name = meta.get("name") if isinstance(meta.get("name"), str) else p.stem
            items.append(
                {
                    "id": p.stem,
                    "name": name,
                    "saved_at": str(meta.get("saved_at", "")),
                }
            )
        items.sort(key=lambda it: it["name"].casefold())
        return items

    def save(self, name: Any, profile: ControllerProfile) -> Dict[str, Any]:
        clean = normalize_name(name)
        pid = profile_id_for(clean)
        target = self._path_for(pid)
        if not target.exists() and len(self._files()) >= MAX_PROFILES:
            raise ValueError(f"Máximo {MAX_PROFILES} perfiles guardados; borra alguno primero.")
        data = json.loads(profile.to_json())
        saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        data["studio_meta"] = {"name": clean, "saved_at": saved_at}
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)
        return {"id": pid, "name": clean, "saved_at": saved_at}

    def load(self, profile_id: Any) -> ControllerProfile:
        target = self._path_for(profile_id)
        if not target.is_file() or target.is_symlink():
            raise ValueError("Perfil no encontrado.")
        return ControllerProfile.from_json(target.read_text(encoding="utf-8"))

    def delete(self, profile_id: Any) -> None:
        target = self._path_for(profile_id)
        if not target.is_file() or target.is_symlink():
            raise ValueError("Perfil no encontrado.")
        target.unlink()
