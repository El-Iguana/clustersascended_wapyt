"""
ASA builds: the one installed (its SteamCMD app manifest) and the latest
public one, cached 5 minutes. The latest is the newest of api.steamcmd.net,
what POK-manager's own update notifier has seen, and any map's installed build. That third-party API can lag
Steam by days (2026-12-16: it still said 27369476 while POK had found
27425485).
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

APP_ID = "2430930"
LATEST_URL = f"https://api.steamcmd.net/v1/info/{APP_ID}"
CACHE_S = 300

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "build": None, "error": ""}


def manifest_path(install_dir: str) -> Path:
    return Path(install_dir) / "steamapps" / f"appmanifest_{APP_ID}.acf"


def version_of(build: Optional[str]) -> Optional[str]:
    """ARK's version for a build, once some map has started on it."""
    from engine import store

    return store.build_versions().get(build) if build else None


def learn_versions(servers) -> None:
    """
    At boot: take each map's last logged version, but only from a log written
    after its install last changed (ctime too: a copied update keeps the
    donor's mtime), so a version is never pinned to a build it did not run.
    """
    from engine import logtail, store

    for s in servers:
        log = logtail.log_path(s.saved_dir)
        try:
            st = manifest_path(s.install_dir).stat()
            if log.stat().st_mtime <= max(st.st_mtime, st.st_ctime):
                continue
        except OSError:
            continue
        store.record_build_version(installed_build(s.install_dir), logtail.last_version(log))


def installed_build(install_dir: str) -> Optional[str]:
    path = manifest_path(install_dir)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    m = re.search(r'"buildid"\s+"(\d+)"', text)
    return m.group(1) if m else None


POK_PENDING = Path(".pok-manager") / "pending_manual_update.env"


def pok_detected_build(install_dirs) -> Optional[str]:
    """
    The newest build POK-manager has reported for these installs. Each running
    container's update_notice_monitor asks Steam itself (``steamcmd
    app_info_print``) every hour and, while the install is behind, writes
    ``<install>/.pok-manager/pending_manual_update.env``. It is one Steam app,
    so a notice from any map applies to all of them.
    """
    best = 0
    for install_dir in install_dirs:
        try:
            text = (Path(install_dir) / POK_PENDING).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r"^AVAILABLE_BUILD_ID=['\"]?(\d+)", text, re.M)
        if m:
            best = max(best, int(m.group(1)))
    return str(best) if best else None


def local_newest_build(install_dirs) -> Optional[str]:
    """
    The newest build known on this host: POK's notices and the installs
    themselves. An installed build was downloaded from Steam, so the latest
    public build is never older than it. Without this floor, a stale
    steamcmd.net answer after an update (POK deletes its notice once the
    install is current) looks like "update available" in reverse.
    """
    dirs = list(install_dirs)
    return newest(pok_detected_build(dirs), *(installed_build(d) for d in dirs))


def _local_build() -> Optional[str]:
    from engine import store

    try:
        return local_newest_build(s.install_dir for s in store.servers())
    except Exception:  # noqa: BLE001 - no database yet, etc.: then steamcmd.net alone
        return None


def newest(*builds: Optional[str]) -> Optional[str]:
    found = [b for b in builds if b and b.isdigit()]
    return max(found, key=int) if found else None


def parse_latest(data: dict) -> Optional[str]:
    try:
        return str(data["data"][APP_ID]["depots"]["branches"]["public"]["buildid"])
    except (KeyError, TypeError):
        return None


_inflight = threading.Event()


def refresh_async(max_age_s: float) -> None:
    """Look the latest build up in the background if the cache is older than ``max_age_s``."""
    with _lock:
        if time.time() - _cache["at"] < max_age_s or _inflight.is_set():
            return
        _inflight.set()

    def run():
        try:
            latest_build(force=True)
        finally:
            _inflight.clear()

    threading.Thread(target=run, name="ca-steam", daemon=True).start()


def cached_latest() -> tuple[Optional[str], str, float]:
    """What the last lookup found, without asking Steam (for the dashboard)."""
    with _lock:
        return _cache["build"], _cache["error"], _cache["at"]


def latest_build(force: bool = False) -> tuple[Optional[str], str]:
    """``(build id, error)``; the error is "" when the lookup worked."""
    with _lock:
        if not force and time.time() - _cache["at"] < CACHE_S and (_cache["build"] or _cache["error"]):
            return _cache["build"], _cache["error"]
    build, error = None, ""
    try:
        req = urllib.request.Request(LATEST_URL, headers={"User-Agent": "clusters-ascended"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            build = parse_latest(json.load(resp))
        if not build:
            error = "Steam's answer had no public build id."
    except Exception as exc:  # noqa: BLE001 - network, JSON
        error = f"Could not ask Steam: {exc}"
    local = _local_build()
    if local and newest(build, local) == local:
        build, error = local, ""
    with _lock:
        _cache.update(at=time.time(), build=build, error=error)
    return build, error
