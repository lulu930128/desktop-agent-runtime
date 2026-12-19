"""Trusted desktop owner for chat, saved-message reading and task notifications."""
import asyncio
from collections import Counter, deque
from copy import deepcopy
from hashlib import sha256
import json
import math
import re
import time
from uuid import uuid4

from loguru import logger

from ..conversations.conversation_utils import finalize_conversation_turn, queue_generated_speech
from ..conversations.primary_output import PrimaryConversationOutput
from ..conversations.single_conversation import _load_tts_pronunciation_entries
from ..conversations.speech_presentation import spoken_draft
from ..conversations.speech_recovery import recover_speech_lane
from ..conversations.tts_manager import TTSTaskManager
from .author import speech_locale
from .voice_policy import LOCAL, Preferences, check, identifier, location, same_chat
from .voice_turn import VoiceTurn

_LABELS = {
    "completed": ("完成", "完了"), "running": ("執行中", "進行中"),
    "waiting": ("待決", "確認待ち"), "failed": ("失敗", "失敗"),
    "unknown": ("未確認", "未確認"),
}
_COALESCE = .35


class DesktopVoice:
    def __init__(self, desktop):
        self.desktop = desktop
        self.prefs = Preferences(desktop)
        self.turns = {}
        self.waiting = {}
        self.active = None
        self.changed = asyncio.Event()
        self.receipts = deque(maxlen=100)
        self.readings = deque(maxlen=32)
        self.summaries = deque(maxlen=32)
        self.latest = {}
        self.pending = {}
        self.jobs = set()
        self.flush = None

    def spawn(self, coro):
        task = asyncio.create_task(coro)
        self.jobs.add(task)

        def done(future):
            self.jobs.discard(future)
            if not future.cancelled() and future.exception():
                logger.warning("Desktop presentation unavailable ({})", type(future.exception()).__name__)
        task.add_done_callback(done)
        return task

    def snapshot(self):
        return deepcopy(dict(
            **self.prefs.values, current=self.prefs.current, focus=self.prefs.focus, device="desktop",
            active=self.active.receipt if self.active else None, receipts=list(self.receipts),
            notifications=[item for item in self.latest.values() if _live(item)],
            summaries=list(self.summaries), settings_unavailable=self.prefs.unavailable,
            persisted=self.prefs.store is not None and not self.prefs.unavailable,
        ))

    def invalidate(self):
        for key, (item, policy, _) in list(self.pending.items()):
            if not _live(item) or not self.prefs.decide(item, policy)[1]:
                self.pending.pop(key)
        for turn in self.turns.values():
            if reason := turn.stale():
                if reason == "focus_changed" and turn.output.audio_sequence:
                    # The sender retains the remaining segments until this one ends.
                    turn.end_after_segment = True
                    continue
                turn.cancel(reason)
        self.changed.set()

    def badge(self, turn):
        row = turn.receipt
        if row["kind"] == "direct" and row["decision"] == "notify" and not turn.stop_reason:
            self.latest[row["request"]] = dict(
                location(row["actor"], row["history"], row["project"]), kind="reply",
                request=row["request"], task=row["request"], version=row["version"], status="completed",
                source=row["source"], expires_at=None, read=False)

    def remember(self, turn, display, lane, settings, evidence):
        """Keep only the spoken projection of completed answers, in this session only."""
        if (not display or not lane or settings["locale"] != "ja-JP"
                or lane.get("state") not in {"ready", "semantic_unverified"}
                or not lane.get("text") or lane.get("missing_units")):
            return
        row = turn.receipt
        key = (row["actor"], row["history"], sha256(display.encode()).digest())
        self.readings.append((key, lane["text"], tuple(evidence)))

    async def manual_lane(self, turn, message, settings, metrics):
        row = turn.receipt
        key = (row["actor"], row["history"], sha256(message.encode()).digest())
        # Exact Japanese prose needs no translation. Other languages require
        # the existing validated Japanese lane, never a new model request.
        lane = await recover_speech_lane(None, display=message, settings=settings, agent=None,
                                         metrics=metrics, send=turn.output)
        if lane and lane.get("text") and not lane.get("missing_units"):
            return lane
        matches = {(text, evidence) for identity, text, evidence in self.readings if identity == key}
        if len(matches) == 1:
            text, evidence = matches.pop()
            settings["policy"] = "summary"
            row["decision"] = "summary"
            return await recover_speech_lane(spoken_draft(text, settings), display=message, settings=settings,
                                             agent=None, metrics=metrics, send=turn.output, evidence=evidence)
        return lane

    def schedule(self, immediate=False):
        if self.flush and not self.flush.done():
            if not immediate:
                return
            self.flush.cancel()
        self.flush = self.spawn(self._flush(immediate))

    async def _flush(self, immediate):
        if not immediate:
            await asyncio.sleep(_COALESCE)
        self.flush = None
        batches = {}
        for key, (item, policy, listeners) in list(self.pending.items()):
            if not _live(item) or not listeners.intersection(self.desktop.recipients(item["actor"])):
                self.pending.pop(key)
                continue
            _, rank, _ = self.prefs.decide(item, policy)
            if not rank:
                self.pending.pop(key)
                continue
            if rank > 3 and any(t.rank == 3 and not t.stop_reason for t in self.turns.values()):
                # Keep the latest version in pending until the lesson is over.
                continue
            self.pending.pop(key)
            batches.setdefault(rank, []).append((item, policy, listeners))
        for rank in sorted(batches):
            entries = batches[rank]
            items = [entry[0] for entry in entries]
            if rank == 5 and all(i["status"] == "running" for i in items):
                # Running work is useful context in a roll-up, never a new completion.
                for entry in entries:
                    self.pending[entry[0]["task"]] = entry
                continue
            lead, policy, _ = entries[0]
            counts = Counter(i["status"] for i in items)
            text = "、".join(f"{counts[k]} 件{v[0]}" for k, v in _LABELS.items() if counts[k])
            spoken = "、".join(f"{counts[k]}件が{v[1]}" for k, v in _LABELS.items() if counts[k]) + "です。"
            key = uuid4().hex
            summary = dict(summary_id=key, items=deepcopy(items), text=text, counts=dict(counts))
            self.summaries.append(summary)

            def valid(entries=entries, rank=rank):
                return all(self.latest.get(i["task"]) is i and _live(i)
                           and self.prefs.decide(i, p)[1] == rank
                           and listeners.intersection(self.desktop.recipients(i["actor"]))
                           for i, p, listeners in entries)

            turn = _standalone(self, dict(lead, summary_id=key, request=key), policy=policy, valid=valid)
            summary.update(speech_request_id=turn.output.request_id, status="queued")
            self.spawn(self._announce(turn, entries, spoken, summary))

    async def _announce(self, turn, entries, spoken, summary):
        await _read(self, turn, spoken)
        summary.update(status=turn.receipt["status"], reason=turn.receipt["reason"])
        # A newer version/read may invalidate one item while still synthesizing.
        # Rebuild only untouched, undispatched items. Never retry uncertain playback.
        if turn.receipt["reason"] == "superseded" and not turn.output.audio_sequence:
            for item, policy, listeners in entries:
                if (self.latest.get(item["task"]) is item and _live(item)
                        and listeners.intersection(self.desktop.recipients(item["actor"]))):
                    self.pending[item["task"]] = item, policy, listeners
            if self.pending:
                self.schedule()


def _owner(desktop):
    if not hasattr(desktop, "_desktop_voice"):
        desktop._desktop_voice = DesktopVoice(desktop)
    return desktop._desktop_voice


async def before_question(desktop, actor, request):
    """Qt may supersede an old answer after the model and history checkpoint."""
    owner = getattr(desktop, "_desktop_voice", None)
    if owner:
        for turn in owner.waiting.values():
            row = turn.receipt
            if row["kind"] == "direct" and row["actor"] == actor and row["request"] == request:
                turn.cancel("new_question")
                await asyncio.wait({turn.parent}, timeout=3)
                break


async def shutdown(desktop):
    owner = getattr(desktop, "_desktop_voice", None)
    if owner:
        owner.pending.clear()
        jobs = list(owner.jobs)
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        del desktop._desktop_voice


def bind_turn(desktop, output, *, actor, history, request, project="", source="local",
              kind="direct", version=1, policy=None):
    owner = _owner(desktop)
    point = location(actor, history or "", project or "")
    if source == "proactive":
        kind = "proactive"
    event = dict(point, request=request or output.request_id, version=version, kind=kind, source=source)
    if any(r["request"] == event["request"] and same_chat(r, point) and r["version"] >= version
           for r in owner.receipts):
        turn = VoiceTurn(owner, output, event, policy=policy)
        turn.cancel("duplicate")
        return turn
    if kind == "direct" and source in LOCAL:
        owner.prefs.current = point
        for old in owner.turns.values():
            if old.rank > 2 and (same_chat(old.receipt, point) or
                                 (old.rank == 3 and not same_chat(owner.prefs.focus, old.receipt)) or
                                 old.receipt["kind"] == "proactive"):
                old.cancel("new_question")
        owner.invalidate()
    return VoiceTurn(owner, output, event, policy=policy)


def _live(item):
    return (not item["read"] and item["status"] in _LABELS
            and (item["expires_at"] is None or item["expires_at"] > time.time()))


def notify(desktop, *, actor, history, task, version, status, project="", source="local",
           expires_at=None, read=False, policy=None):
    owner = _owner(desktop)
    identifier(task)
    check(type(version) is int and type(read) is bool)
    check(expires_at is None or (type(expires_at) in (int, float) and math.isfinite(expires_at)))
    old = owner.latest.get(task)
    if old and old["version"] >= version:
        if read and old["version"] == version:
            old["read"] = True
            owner.pending.pop(task, None)
            owner.invalidate()
        return
    status = {"finished": "completed", "pending": "running", "waiting_user": "waiting",
              "blocked": "waiting", "done": "completed"}.get(status, status)
    item = dict(location(actor, history or "", project or ""), id=task, task=task, version=version,
                status=status, source=source, kind="task", expires_at=expires_at, read=read)
    owner.latest[task] = item
    owner.pending.pop(task, None)
    owner.invalidate()
    reading, rank, reason = owner.prefs.decide(item, policy)
    item.update(device="desktop", mode=owner.prefs.values["mode"], focus=owner.prefs.focus,
                decision=reading, priority=rank, reason=reason)
    if rank and _live(item):
        listeners = frozenset(desktop.recipients(actor))
        if listeners:
            owner.pending[task] = item, policy, listeners
            owner.schedule(immediate=rank == 2)
        else:
            item["reason"] = "offline"


def validate_call(args, *, local=False, owner=False):
    """A authenticates the channel and resolves saved AI text. No client source or text."""
    check(isinstance(args, dict))
    check(not {"local", "source", "owner", "text", "message"}.intersection(args), "DENIED")
    action = identifier(args.get("action", "status"))
    check(local is True or owner is True, "DENIED")
    check(args.get("device", "desktop") == "desktop", "INVALID_DEVICE")
    if action not in ("status", "lookup") and (not local or "remote" in args):
        check(args.get("device") == "desktop", "INVALID_DEVICE")
    check(local or action != "focus", "DENIED")
    return action


async def voice_call(desktop, args, *, local=False, owner=False, message=None):
    action = validate_call(args, local=local, owner=owner)
    state = _owner(desktop)
    if action == "lookup":
        row = next((s for s in state.summaries if s["summary_id"] == args.get("summary_id")), None)
        check(row, "UNKNOWN")
        return deepcopy(dict(row, latest=[state.latest[i["task"]] for i in row["items"]]))
    if action == "read":
        task = identifier(args.get("task"))
        item = state.latest.get(task)
        check(item and type(args.get("version")) is int and item["version"] == args["version"], "CONFLICT")
        item["read"] = True
        state.pending.pop(task, None)
        state.invalidate()
    elif action in ("focus", "pin", "unpin", "settings", "policy"):
        state.prefs.update(action, args)
        state.invalidate()
    elif action == "stop":
        request = args.get("request")
        target = state.active if request is None else state.turns.get(identifier(request))
        if request and not target:
            target = next((t for t in state.turns.values() if t.receipt["request"] == request), None)
        if target:
            target.cancel("user_stop")
            if target.worker:
                await target.finished.wait()
    elif action == "play":
        check(isinstance(message, str) and message.strip(), "UNKNOWN")
        point = location(args.get("actor"), identifier(args.get("history")), args.get("project", ""))
        event = dict(point, kind="manual", source="qt" if local else "web",
                     message_id=identifier(args.get("message_id")), request=uuid4().hex, version=1)
        turn = _standalone(state, event)
        state.spawn(_read(state, turn, message))
        return dict(receipt=deepcopy(turn.receipt))
    else:
        check(action == "status")
    return state.snapshot()


def _standalone(owner, event, *, policy=None, valid=None):
    async def record(raw):
        data = json.loads(raw)
        if data["type"] == "speech-status":
            turn.receipt["detail"] = {k: data[k] for k in ("status", "reason", "missing_segments", "missing_units")
                                      if k in data}

    actor = event["actor"]
    output = PrimaryConversationOutput(record, lambda: owner.desktop.recipients(actor), dict(conf_uid=actor))
    turn = VoiceTurn(owner, output, event, policy=policy, valid=valid)
    return turn


def _context(desktop, actor):
    uid = next((ids[actor] for ids in desktop.channels.values() if actor in ids), None)
    return desktop.host.client_contexts.get(uid)


async def _read(owner, turn, message):
    """Present stored prose or deterministic counts. Never dispatch a model or a tool."""
    desktop = owner.desktop
    output = turn.output
    key = "desktop-voice-" + output.request_id
    manager = TTSTaskManager()
    manager.speech_metrics["request_id"] = output.request_id
    desktop.host.primary_outputs[key] = output

    async def speak():
        ctx = _context(desktop, turn.receipt["actor"])
        if not ctx or not ctx.tts_engine:
            manager.speech_metrics["state"] = "voice_unavailable"
            return
        engine = ctx.tts_engine
        if hasattr(type(engine), "for_voice_turn"):
            engine = engine.for_voice_turn()
        settings = dict(locale=speech_locale(), policy="detailed", route="dual_lane")
        if turn.receipt["kind"] == "manual":
            lane = await owner.manual_lane(turn, message, settings, manager.speech_metrics)
        else:
            lane = spoken_draft(message, settings)
        await queue_generated_speech(
            lane=lane, settings=settings, tts_manager=manager, tts_engine=engine,
            live2d_model=ctx.live2d_model, websocket_send=output,
            pronunciation_entries=_load_tts_pronunciation_entries(ctx))
        await finalize_conversation_turn(manager, output, key)

    try:
        await turn.run(manager, speak)
    finally:
        manager.clear()
        desktop.host.primary_outputs.pop(key, None)


async def present(desktop, actor, step, item, target):
    owner = _owner(desktop)

    host = desktop.host
    receipt = dict(target=target, status="unavailable")
    channel = "agent-work-" + step["attempt"]

    async def record(raw):
        payload = json.loads(raw)
        if payload.get("type") == "speech-status":
            for key in ("status", "reason", "missing_segments", "missing_units"):
                if key in payload:
                    receipt[key] = payload[key]

    # A chat may have started while another role held the voice resource.
    while True:
        uid = next((ids[actor] for ids in desktop.channels.values() if actor in ids), None)
        ctx = host.client_contexts.get(uid)
        if not ctx or not ctx.tts_engine or not desktop.recipients(actor):
            return dict(receipt, error="voice_unavailable")
        task = desktop.workspace.speaking.get(actor) or host.current_conversation_tasks.get(uid)
        if task and not task.done():
            await asyncio.wait({task})
            continue
        break
    desktop.workspace.speaking[actor] = asyncio.current_task()
    manager = TTSTaskManager()
    output = PrimaryConversationOutput(
        record, lambda: desktop.recipients(actor),
        dict(conf_uid=actor, task_id=step["job"], step=step["seq"]),
        on_playback=lambda active: desktop.workspace.playback_changed(step, active),
    )
    host.primary_outputs[channel] = output
    receipt.update(request=output.request_id, voice=getattr(ctx.tts_engine, "voice_id", ""))
    event = dict(actor=actor, history=step.get("history", ""), project=step.get("project", ""),
                 source=step.get("source", "local"), request=step["attempt"], task=step["job"],
                 version=step["seq"], kind="work")
    turn = VoiceTurn(owner, output, event)
    manager.speech_metrics["request_id"] = output.request_id

    async def speak():
        engine = ctx.tts_engine
        if hasattr(type(engine), "for_voice_turn"):
            try:
                engine = engine.for_voice_turn()
            except (ValueError, OSError):
                receipt.update(error="voice_settings_unavailable")
                return
        settings = dict(locale=speech_locale(), policy="summary", route="dual_lane")
        # Citation labels are not numerical claims. The source remains intact in work.
        display = re.sub(r"\[S\d+\.\d+\]", "", item.get("takeaway") or item["text"])
        receipt["source"] = "takeaway" if item.get("takeaway") else "text"
        draft = spoken_draft(item.get("speech"), settings) if item.get("locale") == settings["locale"] else None
        lane = await recover_speech_lane(draft, display=display, settings=settings, agent=ctx.agent_engine,
                    metrics=manager.speech_metrics, send=output, style=ctx.persona.expression(settings["locale"]))
        await queue_generated_speech(lane=lane, settings=settings, tts_manager=manager, tts_engine=engine,
                    live2d_model=ctx.live2d_model, websocket_send=output,
                    pronunciation_entries=_load_tts_pronunciation_entries(ctx), completed_display=display)
        await finalize_conversation_turn(manager, output, channel)
    try:
        await turn.run(manager, speak, dispatched=lambda: desktop.workspace.audio_dispatched(step["job"], step["seq"]))
        if turn.stop_reason or turn.receipt["status"] == "skipped":
            receipt.update(status=turn.receipt["status"], reason=turn.receipt["reason"])
        receipt.update(segments=sorted(output.required_segments), presentations=sorted(output.delivered_audio),
                       repairs=manager.speech_metrics.get("repair_requests", 0))
        if receipt["status"] != "completed" and "error" not in receipt:
            receipt["error"] = "speech_" + receipt["status"]
        return receipt
    except asyncio.CancelledError:
        return dict(receipt, status="interrupted", error="speech_interrupted")
    finally:
        manager.clear()
        host.primary_outputs.pop(channel, None)
        desktop.workspace.speaking.pop(actor, None)
