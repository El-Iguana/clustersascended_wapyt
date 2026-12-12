"""BFF: a cluster's shared settings (the defaults its maps start from)."""
from __future__ import annotations

from pytincture.dataclass import backend_for_frontend, bff_policy


@backend_for_frontend
@bff_policy(application="clusters_ascended")
class ClusterApi:
    def __init__(self, _user: dict = None) -> None:
        self._user = _user or {}

    def new_cluster_info(self) -> dict:
        from engine import clusters

        return {"ok": True, **clusters.defaults()}

    def create(self, values: dict) -> dict:
        """A new, empty cluster with its own ClusterId and folders."""
        from engine import clusters
        from services.auth import actor

        try:
            return {"ok": True, **clusters.create(dict(values or {}), actor=actor(self._user))}
        except clusters.Invalid as exc:
            return {"ok": False, "error": str(exc)}

    def delete(self, cluster_id: str) -> dict:
        """Only a cluster with no maps."""
        from engine import clusters
        from services.auth import actor

        try:
            return {"ok": True, **clusters.delete(str(cluster_id), actor=actor(self._user))}
        except clusters.Invalid as exc:
            return {"ok": False, "error": str(exc)}

    def lineup(self, cluster_id: str) -> dict:
        """The cluster's maps for its Lineup board: automatic ones in order, then the rest."""
        from engine import lineup

        try:
            return {"ok": True, **lineup.overview(str(cluster_id))}
        except lineup.Invalid as exc:
            return {"ok": False, "error": str(exc)}

    def set_lineup(self, cluster_id: str, auto: list, manual: list) -> dict:
        """Save the board: the automatic maps in order (1..k), the rest unranked."""
        from engine import lineup, store
        from services.auth import actor

        cid = str(cluster_id)
        try:
            changed = lineup.apply(cid, list(auto or []), list(manual or []))
            if changed:
                store.audit(actor(self._user), "lineup", cid, {"auto": list(auto or []), "manual": list(manual or [])})
            return {"ok": True, "changed": changed, **lineup.overview(cid)}
        except lineup.Invalid as exc:
            return {"ok": False, "error": str(exc)}

    def start_lineup(self, cluster_id: str) -> dict:
        """Queue starts for the cluster's automatic maps that are stopped, in lineup order."""
        from engine import lineup
        from services.auth import actor

        return lineup.start_auto(str(cluster_id), requested_by=actor(self._user))

    def detail(self, cluster_id: str) -> dict:
        from engine import views

        data = views.cluster_detail(str(cluster_id))
        return {"ok": True, **data} if data else {"ok": False, "error": "Unknown cluster."}

    def save(self, cluster_id: str, values: dict) -> dict:
        from engine import store, views
        from services.auth import actor

        try:
            result = views.save_cluster(str(cluster_id), dict(values or {}))
        except views.Invalid as exc:
            return {"ok": False, "error": str(exc)}
        shown = {k: ("••••••" if "password" in k else v) for k, v in (values or {}).items()}
        store.audit(actor(self._user), "cluster settings", str(cluster_id), shown)
        return {"ok": True, **result}

    def add_map_info(self, cluster_id: str) -> dict:
        """Defaults and requirements for the add-a-map wizard."""
        from engine import addmap

        try:
            return {"ok": True, **addmap.suggest(str(cluster_id))}
        except addmap.Invalid as exc:
            return {"ok": False, "error": str(exc)}

    def add_map(self, cluster_id: str, values: dict) -> dict:
        from engine import supervisor
        from services.auth import actor

        return supervisor.enqueue_add_map(str(cluster_id), dict(values or {}), requested_by=actor(self._user))

    def stop_first(self) -> dict:
        """Whether maps or clusters can be added now: every map stopped, nothing being added."""
        from engine import addmap

        return {"ok": True, "busy": addmap.busy_maps(), "why": addmap.must_stop_first()}

    def stop_all(self) -> dict:
        """Save and stop every running map on this machine (for the wizard)."""
        from engine import state, store, supervisor
        from engine.models import COMMITTED
        from services.auth import actor

        queued = []
        for s in store.servers():
            if state.phase(s.id) in COMMITTED:
                r = supervisor.enqueue("stop", s.id, requested_by=actor(self._user))
                if r.get("ok"):
                    queued.append(s.name)
        return {"ok": True, "queued": queued}
