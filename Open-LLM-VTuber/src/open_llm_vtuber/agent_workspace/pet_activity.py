"""Ephemeral cues for presentation sockets. Never route work payloads to a pet."""
import asyncio
import json

from kuro_launcher.agent_work_contract import SPACE_ACTORS


PHASES = {"choose": "thinking", "read": "reading", "write": "writing", "save": "writing"}
CUES = frozenset(PHASES.values()) | {
    "experiment", "experiment-success", "experiment-failure", "rest", "saved", "failure", "peer", "idle",
}


class PetActivity:
    def __init__(self, desktop):
        self.desktop = desktop
        self.pending = {}
        self.timers = {}

    def emit(self, actor, cue):
        if actor not in SPACE_ACTORS or cue not in CUES:
            return
        try:
            recipients = self.desktop.recipients(actor)
        except Exception:
            return
        data = json.dumps({"type": "pet-activity", "actor": actor, "activity": cue})
        for uid, socket in recipients.items():
            # Each client drains independently. Never delay a claim, model call or receipt.
            key = (uid, id(socket), actor)
            if key not in self.pending:
                queue = asyncio.Queue(maxsize=12)
                task = asyncio.create_task(self._deliver(key, actor, socket, queue))
                self.pending[key] = (task, queue)
            queue = self.pending[key][1]
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(data)

    async def _deliver(self, key, actor, socket, queue):
        try:
            while not queue.empty():
                if self.desktop.recipients(actor).get(key[0]) is not socket:
                    return
                await asyncio.wait_for(socket.send_text(queue.get_nowait()), timeout=1)
        except Exception:
            # Socket teardown or timeout must not affect the actual work.
            pass
        finally:
            self.pending.pop(key, None)

    def active(self, actor, cue):
        self.end(actor)
        self.emit(actor, cue)
        self.timers[actor] = asyncio.get_running_loop().call_later(10, self.active, actor, cue)

    def end(self, actor):
        timer = self.timers.pop(actor, None)
        if timer:
            timer.cancel()

    def companion(self, journal, step):
        from .voice import _owner
        actor = step["actor"]
        prefs = _owner(self.desktop).prefs
        event = dict(kind="task", source="proactive", actor=actor, history="", project="")
        reading, rank, reason = prefs.decide(event)
        if not rank or reading == "mute":
            status = reason
        elif not self.desktop.recipients(actor):
            status = "offline"
        else:
            self.emit(actor, "peer")
            status = "queued"  # A socket enqueue does not prove display or attention.
        with journal.write():
            journal.log(step["job"], "companion", actor, step["seq"], step["attempt"], status)

    def completed(self, journal, steps):
        # A saved draft or reply becomes visible only after job publication.
        actor = steps[0]["actor"]
        decision = steps[0]["result"]
        if decision.get("exchange"):
            self.emit(actor, "peer")
            self.emit(decision["exchange"]["to"], "peer")
        if decision.get("purpose") == "companion":
            self.companion(journal, steps[0])
        if decision["choice"] == "rest":
            self.emit(actor, "rest")
        if steps[3]["state"] == "done":
            self.emit(actor, "saved")
            offer = steps[2]["result"].get("offer")
            if offer:
                self.emit(offer["to"], "peer")
        if decision.get("reply"):
            request = decision["reply"]["request"]
            row = journal.db.execute("""
                SELECT w.actor FROM steps w JOIN jobs j ON j.id=w.job
                WHERE w.job=? AND w.phase='write' AND j.mode='explore'
                  AND j.state='completed' AND j.outcome='saved'
                  AND json_extract(w.result,'$.offer.to')=?
            """, (request, actor)).fetchone()
            if row:
                self.emit(row[0], "peer")

    async def close(self):
        for actor in list(self.timers):
            self.end(actor)
        tasks = [task for task, _ in self.pending.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.pending.clear()
