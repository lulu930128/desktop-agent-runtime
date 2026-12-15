"""Speak a saved contribution using Speech V3 and its real per-segment ACK owner."""
import asyncio
import json
import re

from ..conversations.conversation_utils import finalize_conversation_turn, queue_generated_speech
from ..conversations.single_conversation import _load_tts_pronunciation_entries
from ..conversations.speech_presentation import spoken_draft
from ..conversations.speech_recovery import recover_speech_lane
from ..conversations.tts_manager import TTSTaskManager
from .author import speech_locale
from .store import pack


async def present(desktop, actor, step, item, target):
    from ..conversations.primary_output import PrimaryConversationOutput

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
        await desktop.speech.acquire()
        task = host.current_conversation_tasks.get(uid)
        if (host.client_contexts.get(uid) is ctx and (not task or task.done())
                and actor not in desktop.workspace.speaking):
            break
        desktop.speech.release()
    desktop.workspace.speaking[actor] = asyncio.current_task()
    manager = TTSTaskManager()
    manager.use_desktop_voice(desktop.speech, desktop.playback,
                               lambda: desktop.workspace.audio_dispatched(step["job"], step["seq"]))
    output = PrimaryConversationOutput(
        record, lambda: desktop.recipients(actor),
        dict(conf_uid=actor, task_id=step["job"], step=step["seq"]),
        on_playback=lambda active: desktop.workspace.playback_changed(step, active),
    )
    host.primary_outputs[channel] = output
    receipt.update(request=output.request_id, voice=getattr(ctx.tts_engine, "voice_id", ""))
    try:
        engine = ctx.tts_engine
        if hasattr(type(engine), "for_voice_turn"):
            try:
                engine = engine.for_voice_turn()
            except (ValueError, OSError):
                return dict(receipt, error="voice_settings_unavailable")
        await output(pack(dict(type="control", text="conversation-chain-start")))
        manager.speech_metrics["request_id"] = output.request_id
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
        receipt.update(segments=sorted(output.required_segments), presentations=sorted(output.delivered_audio),
                       repairs=manager.speech_metrics.get("repair_requests", 0))
        if receipt["status"] != "completed":
            receipt["error"] = "speech_" + receipt["status"]
        return receipt
    except asyncio.CancelledError:
        await output(pack(dict(type="control", text="interrupt-signal")))
        return dict(receipt, status="interrupted", error="speech_interrupted")
    finally:
        manager.clear()
        host.primary_outputs.pop(channel, None)
        desktop.workspace.speaking.pop(actor, None)
