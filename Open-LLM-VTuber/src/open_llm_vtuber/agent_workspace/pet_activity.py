"""Ephemeral cues for presentation sockets. Never route work payloads to a pet."""
import asyncio
import json

from loguru import logger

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
        self.check_deferred = True  # also check the original Journal once on startup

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

    @staticmethod
    def _target(journal, steps):
        from . import life_social, peer_review
        step = steps[0]
        actor, key, pick = step["actor"], step["job"], step["result"]
        if pick.get("exchange"):
            target = life_social.cue_target(journal.db, actor, key, pick["exchange"])
            if target:
                return target
        if pick.get("reply") or steps[2]["result"].get("offer"):
            return peer_review.cue_target(journal.db, actor, key)
        return None

    def _cue(self, journal, steps, kind, workspace, *, deferred=False):
        from . import life_budget
        from .voice import _owner
        step = steps[0]
        key = step["job"]
        if journal.db.execute("SELECT 1 FROM events WHERE job=? AND kind=?", (key, kind)).fetchone():
            return
        actor = step["actor"] if kind == "companion" else self._target(journal, steps)
        if actor is None:
            status = "superseded"
        else:
            prefs = _owner(self.desktop).prefs
            event = dict(kind="task", source="proactive", actor=actor, history="", project="")
            reading, rank, reason = prefs.decide(event)
            if not rank or reading == "mute":
                status = reason
            elif actor in self.desktop.paused:
                status = "paused"
            elif not getattr(self.desktop, "recipients", lambda _: {})(actor):
                status = "offline"
            elif kind == "companion" and journal.db.execute("""
                SELECT 1 FROM jobs j JOIN events e ON e.job=j.id
                WHERE j.due=(SELECT due FROM jobs WHERE id=?) AND j.mode='explore'
                  AND j.state='completed' AND e.kind='companion' AND e.reason='queued'
                  AND e.actor<>?
            """, (key, actor)).fetchone():
                # One generic attention cue for a shared slot. Keep both works.
                status = "coalesced"
            else:
                status = "queued"
        if status == "queued":
            busy = life_budget._foreground_turn(self.desktop, actor, False)
            if busy or (workspace and workspace.playing):
                self.check_deferred = True
                if not deferred and not journal.db.execute(
                        "SELECT 1 FROM events WHERE job=? AND kind='cue_wait' AND reason=?", (key, kind)).fetchone():
                    with journal.write():
                        journal.log(key, "cue_wait", step["actor"], step["seq"], step["attempt"], kind)
                # Completion and playback release wake the same Workspace loop.
                return bool(busy and not (workspace and workspace.watch_turn(busy)))
        # Fence the best-effort cue before socket dispatch. Neither a crash nor a
        # reconnect is authority to replay it. This is not a display ACK.
        with journal.write():
            journal.log(key, kind, step["actor"], step["seq"], step["attempt"], status)
        if status == "queued":
            self.emit(actor, "peer")

    def resume(self, workspace, now):
        if not self.check_deferred:
            return
        journal = workspace.journal
        pending = journal.db.execute("""
            SELECT e.job,e.reason FROM events e JOIN jobs j ON j.id=e.job
            WHERE e.kind='cue_wait' AND e.reason IN ('peer_cue','companion')
              AND j.state='completed' AND j.mode='explore'
              AND NOT EXISTS (SELECT 1 FROM events d WHERE d.job=e.job AND d.kind=e.reason)
            ORDER BY e.rowid""").fetchall()
        self.check_deferred = False
        fallback = None
        for key, kind in pending:
            try:
                if self._cue(journal, journal.steps(key), kind, workspace, deferred=True):
                    fallback = now + 3000  # same refresh-only fallback as life_budget
            except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
                logger.debug("Deferred pet activity unavailable ({})", type(exc).__name__)
        return fallback

    def completed(self, journal, steps, *, workspace=None):
        # A saved draft or reply becomes visible only after job publication.
        actor = steps[0]["actor"]
        decision = steps[0]["result"]
        if decision.get("exchange") or decision.get("reply") or steps[2]["result"].get("offer"):
            self._cue(journal, steps, "peer_cue", workspace)
        elif decision.get("purpose") == "companion":
            self._cue(journal, steps, "companion", workspace)
        if decision["choice"] == "rest":
            self.emit(actor, "rest")
        if steps[3]["state"] == "done":
            self.emit(actor, "saved")

    async def close(self):
        for actor in list(self.timers):
            self.end(actor)
        tasks = [task for task, _ in self.pending.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.pending.clear()
