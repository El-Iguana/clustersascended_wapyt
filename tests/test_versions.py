"""ARK's version per Steam build: learnt from "ARK Version:" log lines."""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from engine import logtail, models, steam, store


def test_scan_finds_the_version_line():
    text = ("[2026.12.12-11.52.02:407][  0]ARK Version: 101.19\n"
            "[2026.12.12-11.52.03:000][  0]Something else\n")
    events = logtail.scan(text, datetime(2026, 12, 12, tzinfo=timezone.utc))
    assert [(e.kind, e.version) for e in events] == [("version", "101.19")]


def test_record_and_look_up(data_dir):
    assert steam.version_of("27334769") is None
    store.record_build_version("27334769", "101.19")
    store.record_build_version(None, "1.0")
    store.record_build_version("1", None)
    assert steam.version_of("27334769") == "101.19"
    assert store.build_versions() == {"27334769": "101.19"}


def _map(tmp_path, sid, build, log_text):
    install, saved = tmp_path / sid / "install", tmp_path / sid / "Saved"
    (install / "steamapps").mkdir(parents=True)
    (install / "steamapps" / "appmanifest_2430930.acf").write_text(f'"AppState" {{ "buildid" "{build}" }}')
    (saved / "Logs").mkdir(parents=True)
    (saved / "Logs" / "ShooterGame.log").write_text(log_text)
    return models.Server(sid, "main", sid, f"{sid}_WP", sid, f"asa-{sid}", 7777, 27020,
                         str(install), str(saved))


def test_learn_only_from_logs_newer_than_the_install(data_dir, tmp_path):
    ran = _map(tmp_path, "ran", "200", "[2026.12.12-11.52.02:407][  0]ARK Version: 101.19\n")
    copied = _map(tmp_path, "copied", "300", "[2026.12.01-10.00.00:000][  0]ARK Version: 101.9\n")
    past = time.time() - 3600
    os.utime(copied.saved_dir + "/Logs/ShooterGame.log", (past, past))   # written before the update
    time.sleep(0.05)
    log = ran.saved_dir + "/Logs/ShooterGame.log"                      # written after its install
    os.utime(log, (time.time() + 1, time.time() + 1))
    steam.learn_versions([ran, copied])
    assert store.build_versions() == {"200": "101.19"}


def _pending(tmp_path, name, text):
    install = tmp_path / name
    (install / ".pok-manager").mkdir(parents=True)
    (install / ".pok-manager" / "pending_manual_update.env").write_text(text)
    return str(install)


def test_pok_notice_gives_the_newest_build(tmp_path):
    a = _pending(tmp_path, "a", "INSTALLED_BUILD_ID=27369476\nAVAILABLE_BUILD_ID=27425485\n")
    b = _pending(tmp_path, "b", "INSTALLED_BUILD_ID=27000000\nAVAILABLE_BUILD_ID=27369476\n")
    none = str(tmp_path / "no-notice")
    assert steam.pok_detected_build([a, b, none]) == "27425485"
    assert steam.pok_detected_build([none]) is None


def test_newest_prefers_the_higher_build():
    assert steam.newest("27369476", "27425485") == "27425485"
    assert steam.newest("27425485", None) == "27425485"
    assert steam.newest(None, None) is None


def test_installed_build_is_a_floor_for_latest(tmp_path):
    # After an update POK deletes its notice; steamcmd.net may still be stale.
    updated = tmp_path / "updated"
    (updated / "steamapps").mkdir(parents=True)
    (updated / "steamapps" / "appmanifest_2430930.acf").write_text('"AppState" { "buildid" "27425485" }')
    behind = _pending(tmp_path, "behind", "AVAILABLE_BUILD_ID=27400000\n")
    assert steam.local_newest_build([str(updated), behind]) == "27425485"
    assert steam.newest("27369476", steam.local_newest_build([str(updated)])) == "27425485"
