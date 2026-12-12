"""sync_install with a real rsync: game files follow the donor, per-map files stay."""
from __future__ import annotations

import os
import shutil

import pytest

from engine import lifecycle, podman

pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync")


def _write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def test_copies_game_files_keeps_per_map_ones(tmp_path, monkeypatch):
    shim = tmp_path / "podman"          # "podman unshare rsync ..." without podman
    shim.write_text('#!/bin/sh\nshift\nexec "$@"\n')
    os.chmod(shim, 0o755)
    monkeypatch.setattr(podman, "binary", lambda: str(shim))

    src, dst = tmp_path / "donor", tmp_path / "target"
    manifest = "steamapps/appmanifest_2430930.acf"
    mods = "ShooterGame/Binaries/Win64/ShooterGame/Mods"
    _write(src, manifest, '"AppState" { "buildid" "200" }')
    _write(src, "ShooterGame/Content/Paks/pakchunk0.pak", "new")
    _write(src, f"{mods}/111/mod.pak", "donor's mod")
    _write(src, ".pok-manager/update-notices/asa-donor.200.notified", "")
    _write(dst, manifest, '"AppState" { "buildid" "100" }')
    _write(dst, "ShooterGame/Content/Paks/pakchunk0.pak", "old")
    _write(dst, "ShooterGame/Content/Paks/removed-in-200.pak", "stale")
    _write(dst, f"{mods}/222/mod.pak", "target's mod")
    _write(dst, "ShooterGame/Binaries/Win64/ShooterGame/ModsUserData/222/library.json", "{}")
    _write(dst, "instance_flags/default.dirty", "")
    _write(dst, "ShooterGame/Saved/keep.txt", "world")
    _write(dst, "Engine/Saved/Config/DebugConsole.ini", "mine")
    _write(dst, "ShooterGame/.sentry-native/run/__sentry-event", "crash")
    # Same size and mtime as the donor's: only --checksum notices the change.
    for rel in ("ShooterGame/Content/Paks/pakchunk0.pak", manifest):
        st = (src / rel).stat()
        os.utime(dst / rel, (st.st_atime, st.st_mtime))

    lines = []
    lifecycle.sync_install(str(src), str(dst), lines.append)

    assert (dst / "ShooterGame/Content/Paks/pakchunk0.pak").read_text() == "new"
    assert not (dst / "ShooterGame/Content/Paks/removed-in-200.pak").exists()
    assert '"200"' in (dst / manifest).read_text()
    assert (dst / f"{mods}/222/mod.pak").read_text() == "target's mod"           # its own mods stay
    assert not (dst / f"{mods}/111").exists()                                      # the donor's don't come
    assert (dst / "ShooterGame/Binaries/Win64/ShooterGame/ModsUserData/222/library.json").exists()
    assert (dst / "instance_flags/default.dirty").exists()
    assert (dst / "ShooterGame/Saved/keep.txt").read_text() == "world"
    assert (dst / "Engine/Saved/Config/DebugConsole.ini").read_text() == "mine"
    assert (dst / "ShooterGame/.sentry-native/run/__sentry-event").exists()
    assert not (dst / ".pok-manager").exists()
    assert any(line.startswith("Number of regular files transferred") for line in lines)


def test_a_failing_rsync_raises(tmp_path, monkeypatch):
    shim = tmp_path / "podman"
    shim.write_text('#!/bin/sh\necho "rsync: disk full" >&2\nexit 23\n')
    os.chmod(shim, 0o755)
    monkeypatch.setattr(podman, "binary", lambda: str(shim))
    with pytest.raises(RuntimeError, match="rsync failed \\(23\\): rsync: disk full"):
        lifecycle.sync_install(str(tmp_path / "a"), str(tmp_path / "b"), print)
