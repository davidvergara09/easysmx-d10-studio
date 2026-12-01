"""Check GitHub for a newer release (at most once a day, can be disabled in the app).

Uses the public redirect `https://github.com/<repo>/releases/latest` -> `/releases/tag/vX.Y.Z`
instead of api.github.com: no rate limit, no JSON parsing, and nothing about the user is
sent besides a generic User-Agent.
"""

from __future__ import annotations

import http.client
import re
import time
from typing import Any, Callable, Dict, Optional, Tuple

REPO = "davidvergara09/easysmx-d10-studio"
RELEASES_URL = f"https://github.com/{REPO}/releases"
CHECK_INTERVAL_S = 24 * 3600
_TAG_RE = re.compile(r"/releases/tag/v(\d+)\.(\d+)\.(\d+)/?$")


def parse_version(text: str) -> Tuple[int, int, int]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise ValueError(f"Versión inválida: {text!r}")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def release_url(version: str) -> str:
    parse_version(version)  # validates before building a URL
    return f"{RELEASES_URL}/tag/v{version.lstrip('v')}"


def fetch_latest_version(timeout_s: float = 5.0, user_agent: str = "EasySMX-D10-Studio") -> str:
    """Return the latest released version (e.g. '1.2.0') from the releases/latest redirect."""
    conn = http.client.HTTPSConnection("github.com", timeout=timeout_s)
    try:
        conn.request(
            "HEAD", f"/{REPO}/releases/latest", headers={"User-Agent": user_agent}
        )
        resp = conn.getresponse()
        resp.read()
        location = resp.getheader("Location") or ""
    finally:
        conn.close()
    m = _TAG_RE.search(location)
    if resp.status not in (301, 302, 303, 307, 308) or not m:
        raise RuntimeError(f"Respuesta inesperada de GitHub (HTTP {resp.status})")
    return ".".join(m.groups())


def build_status(
    current: str,
    latest: Optional[str],
    enabled: bool,
    checked_at: float,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    newer = False
    url = None
    if latest:
        try:
            newer = parse_version(latest) > parse_version(current)
            url = release_url(latest)
        except ValueError:
            latest = None
    return {
        "enabled": enabled,
        "current": current,
        "latest": latest,
        "newer": newer,
        "url": url,
        "checked_at": checked_at,
        "error": error,
    }


def check_if_due(
    current: str,
    settings: Any,
    fetch: Callable[[], str] = fetch_latest_version,
    now: Optional[float] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Run the check when enabled and older than CHECK_INTERVAL_S (or forced)."""
    now = time.time() if now is None else now
    enabled = bool(settings.get("update_check"))
    cached = settings.get("latest_release") or {}
    latest = cached.get("version") if isinstance(cached, dict) else None
    last = float(settings.get("last_update_check") or 0.0)
    if not force and (not enabled or now - last < CHECK_INTERVAL_S):
        return build_status(current, latest, enabled, last)
    try:
        latest = fetch()
        parse_version(latest)
    except Exception as exc:  # network down, proxy, blocked host...
        settings.update(last_update_check=now)
        return build_status(current, latest, enabled, now, error=str(exc))
    settings.update(last_update_check=now, latest_release={"version": latest})
    return build_status(current, latest, enabled, now)
