"""
``#/lineup``: one board for which maps start automatically, and in what
order. Two lanes (wapyt Kanban): drag a map between them or up and down.
Top to bottom, the automatic lane then the other, is every map's priority.
Each drop is saved at once; a refused save puts the card back.
"""
from __future__ import annotations

import js

from wapyt import Kanban, KanbanColumn, KanbanConfig, message

from services.fmt import gib, phase_label
from services.host_api import HostApi
from ui.common import Listeners, closest, failed, spawn, toast

AUTO, MANUAL = "auto", "manual"

_CARD = """<div class="ca-lane-card">
  <div class="ca-lane-top"><span class="ca-lane-rank">{rank}</span><b>{title}</b>
    <span class="ca-badge" data-kind="{phaseKind}">{phaseText}</span></div>
  <div class="ca-sub">{clusterText}Needs {needText} running · {startText} to start</div>
</div>"""


def _card(m: dict, many_clusters: bool) -> dict:
    label, kind = phase_label(m["phase"])
    return {"id": m["id"], "title": m["name"], "rank": str(m["priority"]),
            "phaseText": label, "phaseKind": kind,
            "clusterText": f"{m['cluster_name']} · " if many_clusters else "",
            "needText": gib(m["need"]), "startText": gib(m["need_start"]),
            "need": m["need"], "name": m["name"]}


class LineupView:
    def __init__(self, container) -> None:
        self.el = container
        self.listeners = Listeners()
        self.board = None
        self.data: dict = {}
        self._saving = False

    def mount(self) -> None:
        self.el.innerHTML = """
<div class="ca-page" id="ca-lineup">
  <div class="ca-page-head"><a class="ca-back" href="#/">←</a><h1>Lineup</h1></div>
  <section class="ca-card">
    <div class="ca-sub">Drag maps between the lanes, and up or down to set their order. The top map is the most
      important: <b>after a reboot or an app restart</b>, the maps in <b>Start automatically</b> that were running
      come back in this order, one at a time, and when memory runs short the map lowest on the board is stopped
      first. A map you stopped on purpose stays stopped. Changes are saved as you drop them.</div>
    <div class="ca-lineup-fit" id="ca-lineup-fit"></div>
    <div class="ca-note" id="ca-lineup-stale" hidden>The numbers are the maps' current priorities, and they do not
      follow the board yet (top to bottom, automatic lane first).
      <button class="ca-btn" data-act="save_order"><span class="mdi mdi-sort-numeric-ascending"></span>
      Save this order</button></div>
    <div class="ca-actions"><button class="ca-btn ca-primary" data-act="start_lineup">
      <span class="mdi mdi-play-box-multiple-outline"></span> Start them now</button></div>
  </section>
  <div class="ca-lineup-board" id="ca-lineup-board"><div class="ca-empty">Loading…</div></div>
</div>"""
        self.listeners.on(self.el, "click", self._on_click)
        spawn(self.load(), "lineup load")

    def unmount(self) -> None:
        self.listeners.clear()
        if self.board is not None:
            try:
                self.board.destroy()
            except Exception:  # noqa: BLE001 - the page is going anyway
                pass
            self.board = None

    async def load(self) -> None:
        d = await HostApi().lineup_async()
        if failed(d, "load the lineup"):
            return
        self.data = d
        box = js.document.getElementById("ca-lineup-board")
        if not box:
            return
        many = d.get("clusters", 1) > 1
        auto = [_card(m, many) for m in d["maps"] if m["autostart"]]
        manual = [_card(m, many) for m in d["maps"] if not m["autostart"]]
        if not d["maps"]:
            box.innerHTML = '<div class="ca-card ca-empty">No maps yet.</div>'
            return
        box.innerHTML = ""
        self.board = Kanban(KanbanConfig(
            columns=[KanbanColumn(AUTO, "Start automatically", items=auto),
                     KanbanColumn(MANUAL, "Start by hand", items=manual)],
            template=_CARD, add_card=False, reorderable_columns=False, column_width=420,
            empty_text="Drop maps here", label="Map lineup",
        ), container=box)
        self.board.on_move(self._on_move)
        self._show_fit()
        self._show_stale()

    # -- saving ----------------------------------------------------------------

    def _lanes(self) -> tuple[list, list]:
        b = self.board.get_board()
        return [c["id"] for c in b.get(AUTO, [])], [c["id"] for c in b.get(MANUAL, [])]

    def _show_stale(self) -> None:
        note = js.document.getElementById("ca-lineup-stale")
        if not note or self.board is None:
            return
        auto, manual = self._lanes()
        ranks = {m["id"]: m["priority"] for m in self.data.get("maps", [])}
        note.hidden = [ranks.get(i) for i in auto + manual] == list(range(1, len(auto) + len(manual) + 1))

    async def _on_move(self, e: dict) -> None:
        if not await self._save():
            self.board.move_card(e["id"], e["from_column"], e["from_index"])

    async def _save(self) -> bool:
        auto, manual = self._lanes()
        result = await HostApi().set_lineup_async(auto, manual)
        if failed(result, "save the lineup"):
            return False
        self.data = result
        ranks = {m["id"]: m["priority"] for m in result["maps"]}
        for sid, rank in ranks.items():
            try:
                self.board.update_card(sid, {"rank": str(rank)})
            except Exception:  # noqa: BLE001 - a card that is gone
                pass
        self._show_fit()
        self._show_stale()
        if result.get("changed"):
            toast("Lineup saved.", kind="success")
        return True

    def _show_fit(self) -> None:
        box = js.document.getElementById("ca-lineup-fit")
        if not box or self.board is None:
            return
        auto, _manual = self._lanes()
        by_id = {m["id"]: m for m in self.data.get("maps", [])}
        need = sum(by_id[i]["need"] for i in auto if i in by_id)
        budget, most = self.data.get("budget") or 0, self.data.get("max_running") or 0
        if not auto:
            box.innerHTML = "No map starts automatically."
            return
        line = (f"<b>{len(auto)}</b> map{'s' if len(auto) != 1 else ''} start automatically, needing about "
                f"<b>{gib(need)}</b> together once running, of a {gib(budget)} budget"
                + (f" and at most {most} maps at once." if most else "."))
        over = []
        if need > budget:
            over.append("more memory than the budget")
        if most and len(auto) > most:
            over.append(f"more than {most} maps")
        if over:
            line += (f' <span class="ca-warn">That is {" and ".join(over)}: they cannot all run together, so the '
                     "lowest ones wait for room and give up after the wait limit.</span>")
        box.innerHTML = line

    # -- start them now -----------------------------------------------------------

    def _on_click(self, event) -> None:
        btn = closest(event.target, "[data-act]")
        if not btn or btn.disabled:
            return
        act = str(btn.getAttribute("data-act"))
        if act == "start_lineup":
            spawn(self._start(), "start lineup")
        elif act == "save_order" and self.board is not None:
            spawn(self._save(), "save lineup order")

    async def _start(self) -> None:
        if not await message.confirm(
                "Queue a start for every map in Start automatically that is stopped, top first?\n\n"
                "Each one waits its turn, checks memory, starts fully and settles before the next.",
                title="Start them now", ok_text="Queue them"):
            return
        result = await HostApi().start_lineup_async()
        if not failed(result, "queue the starts"):
            toast(f"Queued: {', '.join(result['queued']) or 'nothing (they are all running)'}.", kind="success")


