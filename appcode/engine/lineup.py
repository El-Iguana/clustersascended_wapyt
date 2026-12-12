"""
A cluster's lineup: the maps that start automatically, in order. Only they
have a priority (1 is the most important, per cluster): it orders starts
after a reboot and decides who is stopped first to make room. Maps started
by hand are not in the lineup: they share ``UNRANKED`` (99), so they go
first when room is needed and last after a reboot.
"""
from __future__ import annotations

from engine import state, store

UNRANKED = 99


class Invalid(ValueError):
    pass


def tidy(cluster_id: str) -> bool:
    """True when the automatic maps are 1..k (in their current order) and every other map is unranked."""
    servers = store.servers(cluster_id)
    auto = sorted((s for s in servers if s.autostart), key=lambda s: (s.priority, s.name))
    return ([s.priority for s in auto] == list(range(1, len(auto) + 1))
            and all(s.priority == UNRANKED for s in servers if not s.autostart))


def normalize(cluster_id: str) -> list[str]:
    """Renumber a cluster's lineup in its current order (after a map joins or leaves it). Names changed."""
    servers = store.servers(cluster_id)
    auto = [s.id for s in sorted((s for s in servers if s.autostart), key=lambda s: (s.priority, s.name))]
    manual = [s.id for s in servers if not s.autostart]
    return apply(cluster_id, auto, manual)


def overview(cluster_id: str) -> dict:
    snap = state.snapshot()
    s, host = snap.settings, snap.host
    c = store.cluster(cluster_id)
    if c is None:
        raise Invalid("Unknown cluster.")
    maps = []
    for srv in sorted(store.servers(cluster_id), key=lambda x: (not x.autostart, x.priority, x.name)):
        v = snap.servers[srv.id]
        maps.append({"id": srv.id, "name": srv.name, "priority": srv.priority, "autostart": bool(srv.autostart),
                     "phase": v.phase, "need": v.need, "need_start": v.start_need})
    others = [{"cluster": o.name, "maps": sum(1 for x in store.servers(o.id) if x.autostart)}
              for o in store.clusters() if o.id != cluster_id]
    return {"cluster": {"id": c.id, "name": c.name}, "maps": maps, "tidy": tidy(cluster_id),
            "budget": host.mem_total + s.swap_allowance - s.reserve, "max_running": s.max_running,
            "other_clusters": [o for o in others if o["maps"]]}


def apply(cluster_id: str, auto: list, manual: list) -> list[str]:
    """
    Save a cluster's lineup: ``auto`` in order (1..k, autostart on), ``manual``
    (unranked, autostart off). Every map of the cluster exactly once.
    Returns the names of maps that changed.
    """
    auto, manual = [str(x) for x in auto or []], [str(x) for x in manual or []]
    order = auto + manual
    servers = {s.id: s for s in store.servers(cluster_id)}
    if len(set(order)) != len(order):
        raise Invalid("A map is in the lineup twice.")
    if set(order) != set(servers):
        raise Invalid("The maps have changed since this page was loaded: reload it.")
    changed = []
    for sid in order:
        s = servers[sid]
        want = (auto.index(sid) + 1, True) if sid in auto else (UNRANKED, False)
        if (s.priority, bool(s.autostart)) != want:
            s.priority, s.autostart = want
            store.save_server(s)
            changed.append(s.name)
    return changed


def start_auto(cluster_id: str, requested_by: str = "admin") -> dict:
    """Queue a start for each of the cluster's automatic maps that is stopped, in lineup order."""
    from engine import supervisor

    queued, refused = [], []
    for s in sorted(store.servers(cluster_id), key=lambda x: x.priority):
        if not s.autostart or state.phase(s.id) not in ("stopped", "absent"):
            continue
        r = supervisor.enqueue("start", s.id, requested_by=requested_by)
        if r.get("ok"):
            queued.append(s.name)
        else:
            refused.append(f"{s.name}: {r.get('error')}")
    return {"ok": bool(queued) or not refused, "queued": queued, "refused": refused, "error": "; ".join(refused)}
