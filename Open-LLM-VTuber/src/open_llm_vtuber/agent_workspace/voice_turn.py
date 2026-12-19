"""One cancellable speech phase, separate from the conversation or work task."""
import asyncio
import time

from loguru import logger

from .voice_policy import LOCAL, same_chat


class VoiceTurn:
    def __init__(self, owner, output, event, *, policy=None, valid=None):
        self.owner = owner
        self.output = output
        self.policy = policy
        self.valid = valid
        self.worker = None
        self.parent = None
        self.finished = asyncio.Event()
        self.stop_reason = ""
        self.previous = None
        self.started = False
        self.end_after_segment = False
        subscribers = output.subscribers
        self.listeners = frozenset(subscribers())
        output.subscribers = lambda: {k: v for k, v in subscribers().items() if k in self.listeners}
        self.receipt = dict(event, device="desktop", speech_request_id=output.request_id,
                            status="queued", stages=[], synthesized=[], sent=[], heard="unknown",
                            mode=owner.prefs.values["mode"], focus=owner.prefs.focus)
        self.reading, self.rank, reason = owner.prefs.decide(event, policy)
        self.receipt.update(decision=self.reading, priority=self.rank, reason=reason)
        self.mark("queued")
        output.voice_turn = self
        owner.turns[output.request_id] = self
        owner.receipts.append(self.receipt)

    def mark(self, status, **fields):
        row = self.receipt
        row.update(status=status, **fields)
        if not row["stages"] or row["stages"][-1]["status"] != status:
            row["stages"].append(dict(status=status, at=time.time()))

    def synthesized(self, segment):
        self.receipt["synthesized"].append(segment)
        if not self.receipt["sent"]:
            self.mark("synthesized")

    def sent(self, segment):
        self.previous = segment
        self.receipt["sent"].append(segment)
        if self.receipt["status"] != "playing":
            self.mark("sent")

    def stale(self):
        if self.stop_reason:
            return self.stop_reason
        if not self.rank:
            return self.receipt["reason"]
        if not self.listeners.intersection(self.output.subscribers()):
            return "offline"
        if self.valid and not self.valid():
            return "superseded"
        reading, rank, reason = self.owner.prefs.decide(self.receipt, self.policy)
        if self.end_after_segment or (self.rank == 3 and self.receipt["kind"] == "direct" and not same_chat(
                self.owner.prefs.focus, self.receipt)):
            return "focus_changed"
        if rank != self.rank or reading != self.reading:
            return reason if not rank else "policy_changed"
        return ""

    def allow_pet(self, payload):
        # Even a silent conversation-chain-start resets Electron's audio queue.
        if payload.get("audio"):
            return self.owner.active is self and not self.stale()
        if payload.get("type") == "control" and payload.get("text") == "conversation-chain-start":
            self.started = self.owner.active is self or (
                self.receipt["source"] in LOCAL and self.rank == 3 and
                not self.stop_reason and self.owner.active is None)
        return self.started

    def cancel(self, reason):
        if not self.stop_reason and not self.finished.is_set():
            self.stop_reason = reason
            if self.worker:
                self.worker.cancel()
                self.output.playback_progress.set()
            self.owner.changed.set()

    async def before_send(self):
        # Keep unsent sentences here, where an intervening focus/read/version
        # change can still retract them. Do not enqueue the whole reply in Pet.
        output = self.output
        if self.previous is not None:
            async def at_boundary():
                while any(output.segment_progress.get(uid, {}).get(self.previous) not in {"ended", "failed"}
                          for uid in output.delivered_audio if uid not in output.early_interrupts):
                    output.playback_progress.clear()
                    await output.playback_progress.wait()
            try:
                await asyncio.wait_for(at_boundary(), output.segment_seconds.get(self.previous, 0) + 15)
            except asyncio.TimeoutError:
                self.cancel("segment_timeout")
        reason = self.stale()
        if reason:
            self.cancel(reason)
        return not reason

    def finish(self):
        if self.finished.is_set():
            return
        if self.receipt["status"] == "queued":
            self.mark("skipped", reason=self.stop_reason or "turn_incomplete")
        acknowledgements = self.output.ended_segments
        self.receipt.update(ended=sorted(set.intersection(*acknowledgements.values())) if acknowledgements else [],
                            interrupt_acks=len(self.output.interrupted_recipients))
        owner = self.owner
        if owner.active is self:
            owner.active = None
        owner.turns.pop(self.output.request_id, None)
        owner.waiting.pop(self.output.request_id, None)
        self.finished.set()
        owner.changed.set()
        if owner.pending and self.rank == 3:
            owner.schedule()

    async def run(self, manager, speak, *, dispatched=None):
        """Only this child may be cancelled by voice controls. Text stays on its parent."""
        owner = self.owner
        desktop = owner.desktop
        row = self.receipt
        output = self.output

        async def phase():
            await desktop.speech.acquire()
            manager.use_desktop_voice(desktop.speech, desktop.playback, dispatched)
            manager.voice_turn = self
            if reason := self.stale():
                self.stop_reason = reason
                return
            if not self.started:
                for other in owner.turns.values():
                    if other is not self and other.receipt["actor"] == row["actor"]:
                        other.started = False
                await output.start_presentation()
            if reason := self.stale():
                self.stop_reason = reason
                return
            await speak()

        try:
            owner.badge(self)
            if reason := self.stale():
                self.mark("skipped", reason=reason)
                return
            self.parent = asyncio.current_task()
            owner.waiting[output.request_id] = self
            if self.rank == 2 and owner.active and owner.active.rank > self.rank:
                owner.active.cancel("urgent")
            while (owner.active or min(owner.waiting.values(), key=lambda t: t.rank) is not self
                   or (self.rank > 3 and any(t.rank == 3 and not t.stop_reason for t in owner.turns.values()))):
                owner.changed.clear()
                await owner.changed.wait()
                if reason := self.stale():
                    self.mark("skipped", reason=reason)
                    return
            owner.active = self
            self.worker = asyncio.create_task(phase())
            try:
                await asyncio.shield(self.worker)
            except asyncio.CancelledError:
                if not self.worker.cancelled() or not self.stop_reason:
                    self.worker.cancel()
                    await asyncio.gather(self.worker, return_exceptions=True)
                    self.stop_reason = "turn_cancelled"
                    raise
            except Exception as exc:
                logger.warning("Desktop speech failed ({})", type(exc).__name__)
                self.stop_reason = "speech_error"
            finally:
                if self.stop_reason:
                    # Abort sender before interrupt, retaining the playback lock until ACK.
                    if manager._sender_task:
                        manager._sender_task.cancel()
                    if output.audio_sequence:
                        confirmed = await output.stop_playback()
                        self.mark("interrupted" if confirmed else "unconfirmed", reason=self.stop_reason)
                    else:
                        self.mark("failed" if self.stop_reason == "speech_error" else "skipped",
                                  reason=self.stop_reason)
            if not self.stop_reason:
                status = manager.speech_metrics.get("playback_status")
                row.update(playback=status, missing_segments=sorted(manager.failed_segments | output.missing_segments),
                           missing_units=sorted(manager.missing_units))
                if status == "completed" and output.audio_sequence and output.completed.is_set():
                    self.mark("played")
                elif status in {"timeout", "unconfirmed", "unavailable", "partial"}:
                    self.mark("unconfirmed", reason=status)
                    if status == "timeout":
                        await output.stop_playback()
                elif status == "interrupted":
                    self.mark("interrupted", reason="renderer")
                elif status == "fallback":
                    self.mark("unconfirmed", reason="notice_only")
                else:
                    self.mark("failed", reason=status or manager.speech_metrics.get("state", "no_audio"))
        finally:
            if owner.active is self:
                manager.clear()
            self.finish()
