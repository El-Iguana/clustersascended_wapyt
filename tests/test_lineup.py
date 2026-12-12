"""A cluster's lineup: its automatic maps in order; the rest unranked."""
from __future__ import annotations

import pytest

from engine import lineup, models, store, views

U = lineup.UNRANKED


@pytest.fixture
def maps(data_dir, tmp_path):
    store.save_cluster(models.Cluster("main", "Main", "maincluster", str(tmp_path / "C"), str(tmp_path)))
    store.save_cluster(models.Cluster("other", "Other", "othercluster", str(tmp_path / "C2"), str(tmp_path / "o")))
    for n, (sid, cluster, prio, auto) in enumerate((("lc", "main", 1, True), ("ast", "main", 2, False),
                                                     ("ext", "main", 2, True), ("gen", "main", 3, False),
                                                     ("far", "other", 1, True)), start=1):
        store.save_server(models.Server(sid, cluster, sid.upper(), f"{sid}_WP", sid, f"asa-{sid}",
                                        7700 + n, 27000 + n, str(tmp_path / sid),
                                        str(tmp_path / f"{sid}-saved"), priority=prio, autostart=auto))


def ranks():
    return {s.id: (s.priority, s.autostart) for s in store.servers()}


def test_overview_is_one_cluster_lineup_first(maps):
    d = lineup.overview("main")
    assert [m["id"] for m in d["maps"]] == ["lc", "ext", "ast", "gen"]
    assert d["cluster"]["name"] == "Main" and not d["tidy"]          # ties and ranked hand-started maps
    assert d["other_clusters"] == [{"cluster": "Other", "maps": 1}]
    with pytest.raises(lineup.Invalid):
        lineup.overview("nope")


def test_apply_numbers_only_the_lineup_and_leaves_other_clusters(maps):
    changed = lineup.apply("main", ["ext", "lc"], ["gen", "ast"])
    assert sorted(changed) == ["AST", "EXT", "GEN", "LC"]
    assert ranks() == {"ext": (1, True), "lc": (2, True), "ast": (U, False), "gen": (U, False),
                       "far": (1, True)}
    assert lineup.tidy("main") and lineup.apply("main", ["ext", "lc"], ["ast", "gen"]) == []


def test_apply_refuses_a_stale_or_broken_board(maps):
    with pytest.raises(lineup.Invalid, match="twice"):
        lineup.apply("main", ["lc", "lc"], ["ast", "ext", "gen"])
    with pytest.raises(lineup.Invalid, match="reload"):
        lineup.apply("main", ["lc"], ["ast", "gen"])                          # EXT missing
    with pytest.raises(lineup.Invalid, match="reload"):
        lineup.apply("main", ["lc", "far"], ["ast", "ext", "gen"])            # another cluster's map
    assert ranks()["ext"] == (2, True)


def test_map_settings_join_and_leave_the_lineup_at_the_end(maps):
    lineup.normalize("main")
    assert ranks()["lc"] == (1, True) and ranks()["ext"] == (2, True) and ranks()["gen"] == (U, False)
    views.save_server("gen", {"autostart": True})
    assert ranks()["gen"] == (3, True)
    views.save_server("lc", {"autostart": False})
    assert ranks() == {"lc": (U, False), "ext": (1, True), "gen": (2, True), "ast": (U, False), "far": (1, True)}


def test_start_auto_queues_the_cluster_lineup_in_order(maps, monkeypatch):
    from engine import state, supervisor

    monkeypatch.setattr(state, "phase", lambda sid: "ready" if sid == "lc" else "stopped")
    calls = []
    monkeypatch.setattr(supervisor, "enqueue",
                        lambda kind, sid, requested_by="admin", params=None: calls.append((kind, sid)) or {"ok": True})
    lineup.apply("main", ["gen", "lc", "ext"], ["ast"])
    r = lineup.start_auto("main")
    assert r["ok"] and calls == [("start", "gen"), ("start", "ext")]    # LC runs; AST and FAR are not in it
