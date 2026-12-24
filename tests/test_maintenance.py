"""The maintenance restart: the boot's mod check, the job, its schedule."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from test_orchestrator import _cluster_update_env, cluster_env, log_of, wait_job  # noqa: F401 - fixture

T0 = datetime(2026, 12, 23, 0, 12, 0, tzinfo=timezone.utc)
BOOT = """\
[2026.12.22-19.00.00:000][  0]LogCFCore: Mod: Old Run (111) requires upgrade/downgrade (1 -> 2)
[2026.12.23-00.12.55:026][ 12]LogCFCore: No need to update existing mod: Vanilla with Sprinkles (1188679)
[2026.12.23-00.12.55:026][ 12]LogCFCore: Mod: Winter Wonderland (927090) requires upgrade/downgrade (10348104 -> 10517161)
[2026.12.23-00.12.55:026][ 12]LogCFCore: No need to update existing mod: Awesome  Spyglass! (947033)
[2026.12.23-00.12.55:026][ 12]LogCFCore: Mod: Shiny! Dinos Ascended (928548) requires upgrade/downgrade (9874114 -> 10505133)
[2026.12.23-00.12.55:031][ 12]LogCFCore: Request to Install mod 'Winter Wonderland' (modId=927090, fileId=10517161)
[2026.12.23-00.12.55:033][ 12]LogCFCore: Request to Install mod 'Shiny! Dinos Ascended' (modId=928548, fileId=10505133)
[2026.12.23-00.12.56:040][ 40]LogCFCore: Verifying mod (928548) download ...
[2026.12.23-00.12.57:000][ 50]LogCFCore: Error: Failed unzip mod 928548 (FailedToReadZip)
[2026.12.23-00.13.01:000][190]LogCFCore: Successfully installed mod 'Winter Wonderland' (modId=927090, fileId=10517161)
"""


def test_mod_report_reads_this_boots_check():
    from engine import logtail

    r = logtail.mod_report(BOOT, T0)
    assert set(r.checked) == {"1188679", "927090", "947033", "928548"}      # 111 is the run before
    assert r.updated == {"927090": "Winter Wonderland"}
    assert set(r.failed) == {"928548"}
    assert r.unfinished == {}
    assert r.problems(["1188679", "927090", "947033", "928548", "950970"]) == [
        "not checked this boot: 950970", "failed: Shiny! Dinos Ascended"]


def test_mod_report_a_retry_that_worked_is_not_a_failure_and_a_silent_install_is_unfinished():
    from engine import logtail

    text = BOOT + ("[2026.12.23-00.13.05:000][200]LogCFCore: Successfully installed mod "
                   "'Shiny! Dinos Ascended' (modId=928548, fileId=10505133)\n")
    r = logtail.mod_report(text, T0)
    assert r.failed == {} and set(r.updated) == {"927090", "928548"}
    cut = "\n".join(line for line in BOOT.splitlines() if "Successfully" not in line and "Error" not in line)
    assert logtail.mod_report(cut, T0).unfinished == {"927090": "Winter Wonderland",
                                                      "928548": "Shiny! Dinos Ascended"}


def _mods(cluster_env, ids):
    import dataclasses

    from engine import store

    c = store.cluster("main")
    store.save_cluster(dataclasses.replace(c, defaults={**c.defaults, "mod_ids": list(ids)}))


def _boot_lines(name, lines):
    """Lines the fake logs at each start of ``name``, also once it is recreated (a new mod list)."""
    import json
    import os

    path = Path(os.environ["FAKE_PODMAN_STATE"]) / "state.json"
    data = json.loads(path.read_text())
    data["containers"][name]["boot_lines"] = lines
    data.setdefault("defaults", {}).setdefault(name, {})["boot_lines"] = lines
    path.write_text(json.dumps(data))


CHECK = ["LogCFCore: No need to update existing mod: Dino Depot (942024)",
         "LogCFCore: Mod: Winter Wonderland (927090) requires upgrade/downgrade (1 -> 2)",
         "LogCFCore: Request to Install mod 'Winter Wonderland' (modId=927090, fileId=2)",
         "LogCFCore: Successfully installed mod 'Winter Wonderland' (modId=927090, fileId=2)"]


def test_maintenance_backs_up_updates_and_restarts_only_what_ran(cluster_env, monkeypatch):
    from engine import backups, lifecycle, state, store, supervisor

    monkeypatch.setattr(lifecycle, "WARN_UNIT", 0.01)
    _cluster_update_env(cluster_env, monkeypatch)       # LC, AST running and behind; GEN stopped, current
    made = []
    monkeypatch.setattr(backups, "create",
                        lambda s, c, kind, log, note="", keep=None: made.append((s.id, kind, keep)) or {})
    _mods(cluster_env, ["942024", "927090"])
    for name in ("asa-lc", "asa-ast"):
        _boot_lines(name, CHECK)
    r = supervisor.enqueue_maintenance("main", warn=[1], message="Tuesday maintenance", keep=4)
    assert r["ok"], r
    assert not supervisor.enqueue_update_cluster("main")["ok"]        # one cluster job at a time
    j = wait_job(r["job"]["id"], timeout=60)
    assert j["state"] == "done", log_of(j["id"])
    # One maintenance backup per running map, and no second "pre-update" one.
    assert made == [("lc", "maintenance", 4), ("ast", "maintenance", 4)]
    chat = [c for c in cluster_env["rcons"]["lc"].commands if c.startswith("ServerChat")]
    assert chat[:2] == ["ServerChat Tuesday maintenance in 1 minute.",
                        "ServerChat Restarting now for maintenance. Back in a few minutes!"]
    s = j["summary"]
    assert "Backed up LC, AST." in s and "Running again: LC, AST." in s
    assert "Mods updated: LC: Winter Wonderland; AST: Winter Wonderland." in s
    assert "LC: 2 of 2 mods checked; updated Winter Wonderland." in log_of(j["id"])
    ops = [(c[0], c[-1]) for c in cluster_env["calls"]() if c[0] in ("start", "stop")]
    assert ops[-2:] == [("start", "asa-lc"), ("start", "asa-ast")]
    assert ("start", "asa-gen") not in ops
    assert store.server("lc").desired == "running" and store.server("gen").desired != "running"
    state.request_refresh()


def test_maintenance_with_nothing_to_update_still_restarts_and_flags_a_failed_mod(cluster_env, monkeypatch):
    from engine import backups, state, steam, supervisor

    _cluster_update_env(cluster_env, monkeypatch)
    monkeypatch.setattr(steam, "installed_build", lambda d: "200")       # every map current
    monkeypatch.setattr(backups, "create", lambda s, c, kind, log, note="", keep=None: {})
    _mods(cluster_env, ["942024", "950970"])
    _boot_lines("asa-lc", [
        "LogCFCore: No need to update existing mod: Dino Depot (942024)",
        "LogCFCore: Mod: Birthweaver (950970) requires upgrade/downgrade (1 -> 2)",
        "LogCFCore: Request to Install mod 'Birthweaver' (modId=950970, fileId=2)",
        "LogCFCore: Error: Failed to install mod (950970), error code=28"])
    _boot_lines("asa-ast", CHECK[:1])           # 950970 never checked
    j = wait_job(supervisor.enqueue_maintenance("main")["job"]["id"], timeout=60)
    assert j["state"] == "failed", log_of(j["id"])                     # so it shows
    s = j["summary"]
    assert "Game up to date (build 200)." in s and "Running again: LC, AST." in s
    assert "LC: failed: Birthweaver" in s and "AST: not checked this boot: 950970" in s
    assert not any("Updating" in line for line in log_of(j["id"]).splitlines() if "---" in line)
    state.request_refresh()


def test_maintenance_with_nothing_running_does_nothing(cluster_env):
    from engine import scheduler, store, supervisor

    j = wait_job(supervisor.enqueue_maintenance("main")["job"]["id"])
    assert j["state"] == "done" and "nothing to do" in j["summary"]
    scheduler.ensure_defaults()
    sch = {s["kind"]: s for s in store.schedules("main")}["maintenance"]
    assert not sch["enabled"] and sch["params"]["keep"] == 7
    assert scheduler.run_now(sch["id"]) == "No map was running."


def test_maintenance_schedule_saves_keep_warn_and_message(cluster_env):
    from engine import store, views

    views.save_schedule("main", "maintenance", {"at": "03:30", "days": [6], "enabled": True,
                                                "warn": "10, 2", "message": "Weekly maintenance", "keep": "3"})
    sch = {s["kind"]: s for s in store.schedules("main")}["maintenance"]
    assert (sch["at"], sch["days"], bool(sch["enabled"])) == ("03:30", [6], True)
    assert sch["params"] == {"warn": [10, 2], "message": "Weekly maintenance", "keep": 3}
