"""Forward a primary turn and track its per-renderer playback receipts."""
import asyncio
import json
from uuid import uuid4

from loguru import logger

from .speech_presentation import SPEECH_EMOTIONS


class PrimaryConversationOutput:
    """One primary wait key per turn; Pet is only a presentation recipient."""

    def __init__(self, send, subscribers, identity=None, *, on_playback=None):
        self.send = send
        self.identity = dict(identity or {})
        self.subscribers = subscribers
        self.request_id = uuid4().hex
        self.turn_id = ""
        self.ending = False
        self.pending = set()
        self.completed = asyncio.Event()
        self.synth_complete = False
        self.playback_status = "completed"
        self.audio_sequence = 0
        self.speech_emotion = None
        # /client-ws gives each connection a new UUID. On the first audio the
        # receiving set is fixed, even if nobody was listening at that instant.
        self._listeners = None
        self._offered = {}
        self.delivered_audio = {}
        self.required_segments = set()
        self.segment_seconds = {}
        self.playback_progress = asyncio.Event()
        self.segment_progress = {}
        self._on_playback = on_playback
        self._playing = False
        self._playback_notice = None
        self._notified_playing = False
        self.early_interrupts = set()
        self.disconnected_recipients = set()
        self.missing_segments = set()
        self.voice_turn = None
        self.interrupted_recipients = set()
        self.ended_segments = {}
        self.interrupt_ack = asyncio.Event()

    @staticmethod
    def presentation_payload(payload):
        fields = {
            "audio": ("audio", "display_text", "actions", "speech_status", "volumes", "slice_length", "segment_id", "display_append", "display_contract"),
            "full-text": ("text",),
            "backend-synth-complete": (),
            "speech-status": ("status", "reason", "locale", "missing_segments", "missing_units"),
            "force-new-message": (),
        }
        kind = payload.get("type")
        if kind == "control":
            if payload.get("text") not in {
                "conversation-chain-start", "conversation-chain-end", "interrupt",
                "interrupt-signal", "audio-play-start",
            }:
                return None
            return {"type": kind, "text": payload["text"]}
        if kind not in fields:
            return None
        return {"type": kind, **{key: payload[key] for key in fields[kind] if key in payload}}

    async def __call__(self, raw):
        original = json.loads(raw)
        if original.get("type") == "control" and original.get("text") == "conversation-chain-start":
            self.turn_id = original.get("turn_id", "")
        if original.get("type") == "control" and original.get("text") == "conversation-chain-end":
            self.end_notices()
        # Bind the private turn cue to playable audio, never to display-only packets.
        if original.get("type") == "emotion":
            cue = original.get("emotion")
            self.speech_emotion = cue if isinstance(cue, str) and cue in SPEECH_EMOTIONS else None
        await self.send(json.dumps({**original, "conversation_scope": self.identity, "speech_request_id": self.request_id}, ensure_ascii=False)
                        if self.identity else raw)
        payload = self.presentation_payload(original)
        if payload is None:
            return
        if self.voice_turn and not self.voice_turn.allow_pet(payload):
            return
        subscribers = dict(self.subscribers())
        payload["request_id"] = self.request_id
        if self.identity.get("conf_uid"):
            payload["actor"] = self.identity["conf_uid"]
        if payload["type"] == "audio" and payload.get("audio"):
            if self._listeners is None:
                self._listeners = frozenset(subscribers)
            if self.speech_emotion:
                payload["emotion"] = self.speech_emotion
            if isinstance(payload.get("segment_id"), int):
                segment = payload["segment_id"]
                self.required_segments.add(segment)
                self.segment_seconds[segment] = max(0.0, float(original.get("audio_seconds") or 0.0))
            payload["sequence"] = self.audio_sequence
            self.audio_sequence += 1
        if self._listeners is not None:
            for uid in self._listeners.difference(subscribers):
                self.disconnect(uid)
            subscribers = {uid: sock for uid, sock in subscribers.items()
                           if uid in self._listeners and uid not in self.disconnected_recipients}
        if payload["type"] == "backend-synth-complete":
            self.synth_complete = True
            # A newly connected Pet cannot acknowledge audio it never received.
            self.pending = {uid for uid in subscribers if self.audio_sequence
                            and self.delivered_audio.get(uid) == self.audio_sequence}
            if self.pending & self.early_interrupts:
                self.playback_status = "interrupted"
                self.pending.difference_update(self.early_interrupts)
            if not self.early_interrupts and (not self.pending or len(self.pending) != len(subscribers)):
                self.playback_status = "unavailable"
        for uid, socket in subscribers.items():
            if uid in self.disconnected_recipients:
                continue
            try:
                playing = payload["type"] == "audio" and payload.get("audio")
                if playing and type(payload.get("segment_id")) is int:
                    # The renderer can report "playing" before send_text returns.
                    self._offered.setdefault(uid, set()).add(payload["segment_id"])
                await asyncio.wait_for(socket.send_text(json.dumps(payload)), timeout=2)
                if playing and uid not in self.disconnected_recipients:
                    self.delivered_audio[uid] = self.delivered_audio.get(uid, 0) + 1
                    if self.voice_turn:
                        self.voice_turn.sent(payload.get("segment_id"))
                    logger.info("speech_delivery request_id={} segment={} seconds={}",
                                self.request_id, payload.get("segment_id"), original.get("audio_seconds"))
            except Exception:
                logger.warning(f"Presentation delivery unavailable for {uid}; primary turn continues.")
                self.disconnect(uid)
        if self.synth_complete and not self.pending:
            self.completed.set()

    def _report_playback(self):
        """Only an accepted renderer event can move a job from preparation to playback."""
        playing = not self.completed.is_set() and any(
            uid not in self.disconnected_recipients and uid not in self.early_interrupts
            and (not self.synth_complete or uid in self.pending) and "playing" in phases.values()
            for uid, phases in self.segment_progress.items()
        )
        if playing != self._playing:
            self._playing = playing
            if playing and self.voice_turn:
                self.voice_turn.mark("playing")
            if self._on_playback is not None:
                self._on_playback(playing)

            if (self.identity.get("client_uid") and self.turn_id and not self.ending
                    and (self._playback_notice is None or self._playback_notice.done())):
                self._playback_notice = asyncio.create_task(self._notify_playback())

    def end_notices(self):
        self.ending = True
        if self._playback_notice and not self._playback_notice.done():
            self._playback_notice.cancel()

    async def _notify_playback(self):
        """A slow Qt channel may skip intermediate states, never stall a Pet ACK."""
        try:
            while not self.ending and self._notified_playing != self._playing:
                value = self._playing
                await self.send(json.dumps(dict(
                    type="speech-playback", playing=value, conversation_scope=self.identity,
                    speech_request_id=self.request_id, turn_id=self.turn_id,
                )))
                self._notified_playing = value
        except Exception as exc:
            logger.warning("Qt playback state unavailable ({})", type(exc).__name__)

    @property
    def audio_route_lost(self):
        """Before the first segment, a connecting renderer can still join."""
        return self._listeners is not None and not any(self._listening(uid) for uid in self._listeners)

    def _listening(self, uid):
        if self.completed.is_set() or uid in self.disconnected_recipients or uid in self.early_interrupts:
            return False
        if self.synth_complete and uid not in self.pending:
            return False
        return uid in self.subscribers() and (self._listeners is None or uid in self._listeners)

    def observe_segment(self, uid, request_id, segment, phase):
        if request_id != self.request_id or type(segment) is not int or segment not in self.required_segments:
            return
        if phase not in ("playing", "ended", "failed") or not self._listening(uid):
            return
        if self._listeners is not None and segment not in self._offered.get(uid, ()):
            return
        progress = self.segment_progress.setdefault(uid, {})
        if progress.get(segment) in {"ended", "failed"} or progress.get(segment) == phase:
            return
        progress[segment] = phase
        self._report_playback()
        self.playback_progress.set()
        logger.info("speech_playback_segment request_id={} segment={} phase={}", request_id, segment, phase)

    def acknowledge(self, uid, request_id, status="completed", ended_segments=None):
        if request_id != self.request_id or not self._listening(uid):
            return
        if status not in ("completed", "failed", "interrupted"):
            return
        if not self.synth_complete and status != "interrupted":
            return
        if status == "interrupted":
            self.interrupted_recipients.add(uid)
            self.interrupt_ack.set()
        if isinstance(ended_segments, list):
            self.ended_segments[uid] = {s for s in ended_segments if type(s) is int} & self.required_segments
        logger.info("speech_pet_receipt request_id={} status={}", request_id, status)
        if not self.synth_complete:
            if isinstance(ended_segments, list):
                for segment in ended_segments:
                    self.observe_segment(uid, request_id, segment, "ended")
            self.early_interrupts.add(uid)
            self.playback_progress.set()
            self._report_playback()
            return
        if uid in self.pending:
            if self.required_segments:
                ended = self.ended_segments.get(uid, set())
                missing = self.required_segments - ended
                self.missing_segments.update(missing)
                if missing and status in {"completed", "failed"}:
                    status = "partial" if self.required_segments & ended else ("failed" if status == "failed" else "unconfirmed")
            if status != "completed":
                self.playback_status = status
            self.pending.discard(uid)
            if not self.pending:
                self.completed.set()
                self.playback_progress.set()
            self._report_playback()

    def disconnect(self, uid):
        # A terminal receipt remains authoritative even if its renderer
        # closes while a second listener or the primary UI is still busy.
        if self.completed.is_set() or (self.synth_complete and uid not in self.pending):
            return
        if uid in self.pending or uid in self.delivered_audio or (self._listeners and uid in self._listeners):
            self.playback_status = "unavailable"
            self.disconnected_recipients.add(uid)
        self.delivered_audio.pop(uid, None)
        self.pending.discard(uid)
        self.playback_progress.set()
        if self.synth_complete and not self.pending:
            self.completed.set()
        self._report_playback()

    async def start_presentation(self):
        """Start a delayed Pet presentation without restarting the Qt conversation."""
        frame = json.dumps(dict(type="control", text="conversation-chain-start",
                                request_id=self.request_id, actor=self.voice_turn.receipt["actor"]))
        self.voice_turn.started = True
        for uid, socket in self.subscribers().items():
            try:
                await asyncio.wait_for(socket.send_text(frame), timeout=2)
            except Exception:
                self.disconnect(uid)

    async def stop_playback(self):
        """Interrupt just this Pet request. Never route it through Qt's turn interrupt."""
        listeners = set(self._listeners or ())
        if not listeners:
            return False
        frame = json.dumps(dict(type="control", text="interrupt-signal", request_id=self.request_id))
        async def stop():
            await asyncio.gather(*(sock.send_text(frame) for uid, sock in self.subscribers().items()
                                   if uid in listeners - self.interrupted_recipients))
            while not listeners <= self.interrupted_recipients:
                self.interrupt_ack.clear()
                await self.interrupt_ack.wait()
        try:
            await asyncio.wait_for(stop(), timeout=1)
        except Exception:
            return False
        return True

    async def wait_for_playback(self):
        # Existing Electron watchdog declares a stationary player failed after
        # 15s. Budget the still outstanding measured media plus that stall window.
        while not self.completed.is_set():
            # A stop can race the final send. Python 3.10 wait_for may return
            # that completed send despite cancellation, so check the intent too.
            if self.voice_turn and self.voice_turn.stop_reason:
                raise asyncio.CancelledError
            self.playback_progress.clear()
            remaining = max((sum(seconds for n, seconds in self.segment_seconds.items()
                                 if self.segment_progress.get(uid, {}).get(n) not in {"ended", "failed"})
                             for uid in self.pending), default=0)
            try:
                await asyncio.wait_for(self.playback_progress.wait(), remaining + 15)
            except asyncio.TimeoutError:
                if not self.completed.is_set():
                    self.playback_status = "timeout"
                    self.completed.set()
                    self._report_playback()
                    break
        if self.playback_status == "unavailable" and not self._listeners:
            self.missing_segments.update(self.required_segments)
        for uid in self.pending | self.early_interrupts | self.disconnected_recipients:
            self.missing_segments.update(n for n in self.required_segments if
                                         self.segment_progress.get(uid, {}).get(n) != "ended")
        return {"type": "frontend-playback-complete", "request_id": self.request_id,
                "status": self.playback_status, "missing_segments": sorted(self.missing_segments)}
