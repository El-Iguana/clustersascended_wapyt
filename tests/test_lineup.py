"""The lineup board's engine: autostart lane + host-wide priority."""
from __future__ import annotations

import pytest

from engine import lineup, models, store


@pytest.fixture
def maps(data_dir, tmp_path):
    store.save_cluster(models.Cluster("main", "Main", "maincluster", str(tmp_path / "C"), str(tmp_path)))
    store.save_cluster(models.Cluster("other", "Other", "othercluster", str(tmp_path / "C2"), str(tmp_path / "o")))
    for prio, (sid, cluster, auto) in enumerate((("lc", "main", True), ("ast", "main", False),
                                                  ("gen", "main", False), ("far", "other", True)), start=1):
        store.save_server(models.Server(sid, cluster, sid.upper(), f"{sid}_WP", sid, f"asa-{sid}",
                                        7700 + prio, 27000 + prio, str(tmp_path / sid),
                                        str(tmp_path / f"{sid}-saved"), priority=prio, autostart=auto))


def test_overview_lists_every_map_in_priority_order(maps):
    d = lineup.overview()
    assert [m["id"] for m in d["maps"]] == ["lc", "ast", "gen", "far"]
    assert [m["autostart"] for m in d["maps"]] == [True, False, False, True]
    assert d["clusters"] == 2 and d["budget"] > 0
    assert d["maps"][3]["cluster_name"] == "Other"


def test_apply_renumbers_and_sets_autostart(maps):
    changed = lineup.apply(["gen", "lc"], ["far", "ast"])
    got = {s.id: (s.priority, s.autostart) for s in store.servers()}
    assert got == {"gen": (1, True), "lc": (2, True), "far": (3, False), "ast": (4, False)}
    assert sorted(changed) == ["AST", "FAR", "GEN", "LC"]
    assert lineup.apply(["gen", "lc"], ["far", "ast"]) == []          # nothing to change


def test_apply_refuses_a_stale_or_broken_board(maps):
    with pytest.raises(lineup.Invalid, match="twice"):
        lineup.apply(["lc", "lc"], ["ast", "gen", "far"])
    with pytest.raises(lineup.Invalid, match="reload"):
        lineup.apply(["lc"], ["ast", "gen"])                          # FAR missing
    with pytest.raises(lineup.Invalid, match="reload"):
        lineup.apply(["lc", "ghost"], ["ast", "gen", "far"])
    assert {s.id: s.priority for s in store.servers()} == {"lc": 1, "ast": 2, "gen": 3, "far": 4}


def test_start_auto_queues_the_automatic_maps_top_first(maps, monkeypatch):
    from engine import state, supervisor

    monkeypatch.setattr(state, "phase", lambda sid: "ready" if sid == "lc" else "stopped")
    calls = []
    monkeypatch.setattr(supervisor, "enqueue",
                        lambda kind, sid, requested_by="admin", params=None: calls.append((kind, sid)) or {"ok": True})
    lineup.apply(["far", "gen", "lc"], ["ast"])
    r = lineup.start_auto()
    assert r["ok"] and calls == [("start", "far"), ("start", "gen")]   # LC already runs; AST is by hand
