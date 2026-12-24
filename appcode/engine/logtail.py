"""
Reading ASA's ShooterGame.log (``<saved_dir>/Logs/ShooterGame.log``).

Lines start with a UTC stamp, ``[2026.11.11-12.15.50:042][232]``. Readiness
only counts a line stamped after the start we are waiting on: the file can
still hold the previous run's "advertising for join" (the old updater matched
exactly that and declared a server ready too early).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_STAMP = re.compile(r"^\[(\d{4})\.(\d{2})\.(\d{2})-(\d{2})\.(\d{2})\.(\d{2}):(\d{3})\]")
READY = re.compile(r"Server has completed startup and is now advertising for join\.(?: \(([\d.]+)GB Mem\))?")
HANG = re.compile(r"Hang detected on GameThread")
VERSION = re.compile(r"ARK Version: (\d+(?:\.\d+)+)")


def stamp(line: str) -> Optional[datetime]:
    m = _STAMP.match(line)
    if not m:
        return None
    y, mo, d, h, mi, s, ms = (int(g) for g in m.groups())
    try:
        return datetime(y, mo, d, h, mi, s, ms * 1000, tzinfo=timezone.utc)
    except ValueError:
        return None


@dataclass
class Event:
    kind: str                 # "ready" | "hang" | "version"
    at: datetime
    mem_gb: Optional[float] = None
    version: Optional[str] = None


def scan(text: str, since: datetime) -> list[Event]:
    """Ready, hang and game-version events stamped at or after ``since``."""
    events = []
    for line in text.splitlines():
        if "advertising for join" not in line and "Hang detected" not in line and "ARK Version" not in line:
            continue
        at = stamp(line)
        if at is None or at < since:
            continue
        m = READY.search(line)
        if m:
            events.append(Event("ready", at, float(m.group(1)) if m.group(1) else None))
        elif HANG.search(line):
            events.append(Event("hang", at))
        elif (v := VERSION.search(line)):
            events.append(Event("version", at, version=v.group(1)))
    return events


def last_version(path: Path) -> Optional[str]:
    """The last "ARK Version: x.y" in a log, or None."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = VERSION.findall(text)
    return found[-1] if found else None


def log_path(saved_dir: str) -> Path:
    return Path(saved_dir) / "Logs" / "ShooterGame.log"


class Follower:
    """
    Reads a growing log incrementally (by inode and offset), so polling every
    few seconds does not re-read a 10 MB file. A new inode (ASA rotates the
    log on each start) restarts from the top.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.inode = None
        self.offset = 0
        self._partial = ""

    def read_new(self) -> str:
        try:
            st = os.stat(self.path)
        except OSError:
            return ""
        if st.st_ino != self.inode or st.st_size < self.offset:
            self.inode, self.offset, self._partial = st.st_ino, 0, ""
        if st.st_size == self.offset:
            return ""
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            data = fh.read(st.st_size - self.offset)
        self.offset += len(data)
        text = self._partial + data.decode("utf-8", "replace")
        head, sep, tail = text.rpartition("\n")
        self._partial = tail
        return head + sep if sep else ""


def ready_reading_history(logs_dir: Path) -> list[float]:
    """Every "(xx GB Mem)" readiness reading in a Logs folder (seeds needs)."""
    out = []
    for path in sorted(Path(logs_dir).glob("ShooterGame*.log")):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in READY.finditer(text):
            if m.group(1):
                out.append(float(m.group(1)))
    return out


# -- the boot's mod check (ASA's CurseForge client, "LogCFCore") ---------------
# Each boot checks every mod on its -mods list against CurseForge and logs one of:
#   No need to update existing mod: Dino Depot (942024)
#   Mod: Winter Wonderland (927090) requires upgrade/downgrade (10348104 -> 10517161)
#   Request to Install mod 'Winter Wonderland' (modId=927090, fileId=10517161)
#   Successfully installed mod 'Winter Wonderland' (modId=927090, fileId=10517161)
#   Error: Failed to install mod (950970), error code=28
_MOD_CURRENT = re.compile(r"LogCFCore: No need to update existing mod: (.*) \((\d+)\)\s*$")
_MOD_UPGRADE = re.compile(r"LogCFCore: Mod: (.*) \((\d+)\) requires upgrade/downgrade")
_MOD_REQUEST = re.compile(r"LogCFCore: Request to Install mod '(.*)' \(modId=(\d+)")
_MOD_DONE = re.compile(r"LogCFCore: Successfully installed mod '(.*)' \(modId=(\d+)")
_MOD_ERROR = re.compile(r"LogCFCore: Error: .*?(?:[Mm]od[ =(]+(\d+)|modId=(\d+))")


@dataclass
class ModReport:
    checked: dict            # id -> name: every mod this boot looked at
    updated: dict            # id -> name: installed or upgraded this boot
    failed: dict             # id -> the error line
    unfinished: dict         # id -> name: asked to install, never said it finished

    def problems(self, expected: list[str]) -> list[str]:
        """Plain sentences for anything wrong with ``expected`` (mod ids in load order)."""
        out = []
        missing = [m for m in expected if m not in self.checked]
        if missing:
            out.append(f"not checked this boot: {', '.join(missing)}")
        if self.failed:
            out.append("failed: " + ", ".join(f"{self.checked.get(i, i)}" for i in self.failed))
        if self.unfinished:
            out.append("did not finish installing: " + ", ".join(self.unfinished.values()))
        return out


def mod_report(text: str, since: datetime) -> ModReport:
    """The mod check of the boot whose lines are stamped at or after ``since``."""
    checked, requested, installed, failed = {}, {}, {}, {}
    for line in text.splitlines():
        if "LogCFCore" not in line:
            continue
        at = stamp(line)
        if at is None or at < since:
            continue
        if m := (_MOD_CURRENT.search(line) or _MOD_UPGRADE.search(line)):
            checked[m.group(2)] = m.group(1)
        elif m := _MOD_REQUEST.search(line):
            requested[m.group(2)] = m.group(1)
            checked.setdefault(m.group(2), m.group(1))
        elif m := _MOD_DONE.search(line):
            installed[m.group(2)] = m.group(1)
        elif m := _MOD_ERROR.search(line):
            mod_id = m.group(1) or m.group(2)
            failed.setdefault(mod_id, line.split("LogCFCore: ", 1)[-1].strip())
    for mod_id in installed:
        failed.pop(mod_id, None)          # a retry within the boot that worked
    unfinished = {i: n for i, n in requested.items() if i not in installed and i not in failed}
    return ModReport(checked, installed, failed, unfinished)
