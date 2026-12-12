"""
The lineup: which maps start automatically, and every map's priority, on one
board. Priority is host-wide (1 is the most important): it orders starts
after a reboot and decides who is stopped first to make room. Saving a
lineup renumbers every map 1..N, the automatic lane first.
"""
from __future__ import annotations

from engine import state, store


class Invalid(ValueError):
    pass


def overview() -> dict:
    snap = state.snapshot()
    s, host = snap.settings, snap.host
    clusters = {c.id: c.name for c in store.clusters()}
    maps = []
    for srv in sorted(store.servers(), key=lambda x: (x.priority, x.name)):
        v = snap.servers[srv.id]
        maps.append({"id": srv.id, "name": srv.name, "cluster": srv.cluster,
                     "cluster_name": clusters.get(srv.cluster, srv.cluster), "priority": srv.priority,
                     "autostart": bool(srv.autostart), "desired": srv.desired, "phase": v.phase,
                     "need": v.need, "need_start": v.start_need})
    return {"maps": maps, "budget": host.mem_total + s.swap_allowance - s.reserve,
            "max_running": s.max_running, "clusters": len(clusters)}


def apply(auto: list, manual: list) -> list[str]:
    """
    Save a lineup: ``auto`` and ``manual`` are map ids, most important first.
    Every map must appear exactly once. Returns the names of maps that changed.
    """
    order = [str(x) for x in list(auto or []) + list(manual or [])]
    servers = {s.id: s for s in store.servers()}
    if len(set(order)) != len(order):
        raise Invalid("A map is in the lineup twice.")
    missing, unknown = set(servers) - set(order), set(order) - set(servers)
    if missing or unknown:
        raise Invalid("The maps have changed since this page was loaded: reload it.")
    auto_ids = {str(x) for x in auto or []}
    changed = []
    for rank, sid in enumerate(order, start=1):
        s = servers[sid]
        want_auto = sid in auto_ids
        if s.priority != rank or bool(s.autostart) != want_auto:
            s.priority, s.autostart = rank, want_auto
            store.save_server(s)
            changed.append(s.name)
    return changed


def start_auto(requested_by: str = "admin") -> dict:
    """Queue a start for each automatic map that is stopped, most important first."""
    from engine import supervisor

    queued, refused = [], []
    for s in sorted(store.servers(), key=lambda x: x.priority):
        if not s.autostart or state.phase(s.id) not in ("stopped", "absent"):
            continue
        r = supervisor.enqueue("start", s.id, requested_by=requested_by)
        (queued if r.get("ok") else refused).append(s.name if r.get("ok") else f"{s.name}: {r.get('error')}")
    return {"ok": bool(queued) or not refused, "queued": queued, "refused": refused, "error": "; ".join(refused)}


