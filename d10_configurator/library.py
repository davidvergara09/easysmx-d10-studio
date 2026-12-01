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
from .templates import DEFAULT_ICON, PROFILE_ICONS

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

    def _read_raw(self, target: Path) -> Dict[str, Any]:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("Perfil dañado.")
        return raw

    @staticmethod
    def _meta(raw: Dict[str, Any], fallback_name: str) -> Dict[str, Any]:
        meta = raw.get("studio_meta") if isinstance(raw.get("studio_meta"), dict) else {}
        name = meta.get("name") if isinstance(meta.get("name"), str) else fallback_name
        icon = meta.get("icon") if meta.get("icon") in PROFILE_ICONS else DEFAULT_ICON
        return {"name": name, "icon": icon, "saved_at": str(meta.get("saved_at", ""))}

    def list(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for p in self._files():
            try:
                raw = self._read_raw(p)
            except (OSError, ValueError):
                continue
            items.append({"id": p.stem, **self._meta(raw, p.stem)})
        items.sort(key=lambda it: it["name"].casefold())
        return items

    def is_empty(self) -> bool:
        return not self._files()

    def _write(self, target: Path, profile: ControllerProfile, meta: Dict[str, Any]) -> None:
        data = json.loads(profile.to_json())
        data["studio_meta"] = meta
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(target)

    def save(self, name: Any, profile: ControllerProfile, icon: Any = None) -> Dict[str, Any]:
        """Create (or overwrite, same name) a profile."""
        clean = normalize_name(name)
        pid = profile_id_for(clean)
        target = self._path_for(pid)
        if not target.exists() and len(self._files()) >= MAX_PROFILES:
            raise ValueError(f"Máximo {MAX_PROFILES} perfiles guardados; borra alguno primero.")
        if icon not in PROFILE_ICONS:
            icon = DEFAULT_ICON
            if target.exists():
                try:
                    icon = self._meta(self._read_raw(target), clean)["icon"]
                except (OSError, ValueError):
                    pass
        saved_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        meta = {"name": clean, "icon": icon, "saved_at": saved_at}
        self._write(target, profile, meta)
        return {"id": pid, **meta}

    def update(self, profile_id: Any, profile: ControllerProfile) -> Dict[str, Any]:
        """Replace the settings of an existing profile, keeping its name and icon."""
        target = self._existing(profile_id)
        meta = self._meta(self._read_raw(target), str(profile_id))
        meta["saved_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._write(target, profile, meta)
        return {"id": profile_id, **meta}

    def get(self, profile_id: Any) -> Dict[str, Any]:
        """Profile metadata + settings without touching the app draft."""
        target = self._existing(profile_id)
        raw = self._read_raw(target)
        return {"id": profile_id, **self._meta(raw, str(profile_id)), "profile": ControllerProfile.from_json(json.dumps(raw))}

    def rename(self, profile_id: Any, new_name: Any, icon: Any = None) -> Dict[str, Any]:
        target = self._existing(profile_id)
        raw = self._read_raw(target)
        meta = self._meta(raw, str(profile_id))
        clean = normalize_name(new_name)
        new_id = profile_id_for(clean)
        new_target = self._path_for(new_id)
        if new_id != profile_id and new_target.exists():
            raise ValueError("Ya existe un perfil con ese nombre.")
        meta["name"] = clean
        if icon in PROFILE_ICONS:
            meta["icon"] = icon
        self._write(new_target, ControllerProfile.from_json(json.dumps(raw)), meta)
        if new_id != profile_id:
            target.unlink()
        return {"id": new_id, **meta}

    def duplicate(self, profile_id: Any, copy_suffix: str = "copia") -> Dict[str, Any]:
        info = self.get(profile_id)
        base = info["name"]
        for n in range(1, 100):
            label = f"{base} ({copy_suffix})" if n == 1 else f"{base} ({copy_suffix} {n})"
            if len(label) > MAX_NAME_LEN:
                label = label[-MAX_NAME_LEN:]
            if not self._path_for(profile_id_for(normalize_name(label))).exists():
                return self.save(label, info["profile"], icon=info["icon"])
        raise ValueError("Demasiadas copias de este perfil.")

    def _existing(self, profile_id: Any) -> Path:
        target = self._path_for(profile_id)
        if not target.is_file() or target.is_symlink():
            raise ValueError("Perfil no encontrado.")
        return target

    def load(self, profile_id: Any) -> ControllerProfile:
        return ControllerProfile.from_json(self._existing(profile_id).read_text(encoding="utf-8"))

    def delete(self, profile_id: Any) -> None:
        self._existing(profile_id).unlink()
