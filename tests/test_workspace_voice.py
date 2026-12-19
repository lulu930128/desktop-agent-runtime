"""Isolated desktop voice integration. No live model, history, audio or loopback."""
import asyncio
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4

import test_multilingual_speech as fixture
from open_llm_vtuber.agent_workspace import voice
from open_llm_vtuber.agent_workspace.receipts import Receipts
from open_llm_vtuber.agent_workspace.gateway import Gateway
from open_llm_vtuber.agent_workspace.records import WorkError
from open_llm_vtuber.conversations.primary_output import PrimaryConversationOutput
from open_llm_vtuber.conversations.single_conversation import _turn_id, process_single_conversation


class TurnIdentityTests(unittest.TestCase):
    def test_only_explicit_uuid_strings_are_reused(self):
        value = uuid4()
        for valid in (value.hex, str(value), str(value).upper()):
            self.assertEqual(_turn_id(SimpleNamespace(workspace_turn_id=valid)), valid)
        other = [None, "", value, "not-a-uuid", "x" * 32, value.hex + "----", 42]
        outputs = [AsyncMock(), SimpleNamespace(), *(SimpleNamespace(workspace_turn_id=x) for x in other)]
        generated = [_turn_id(output) for output in outputs]
        self.assertEqual(len(set(generated)), len(outputs))
        for identity in generated:
            self.assertEqual(len(identity), 32)
            self.assertEqual(UUID(identity).version, 4)
            self.assertNotEqual(identity, value.hex)


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    context = fixture.ConversationTests.context

    def setUp(self):
        fixture.ConversationTests.setUp(self)
        self.ctx, self.llm, _ = self.context([["今日は晴れです。" + fixture.footer("今日は晴れです。")]])
        host = SimpleNamespace(primary_outputs={}, client_contexts={"a": self.ctx, "b": self.ctx})
        self.sockets = {"fixture": {"a": self}, "peer": {"b": self}}
        self.desktop = SimpleNamespace(host=host, playback=asyncio.Lock(), speech=asyncio.Lock(),
                                       workspace=SimpleNamespace(journal=SimpleNamespace(path=self.settings.parent / "work.db")),
                                       channels={"qt": {"fixture": "a", "peer": "b"}},
                                       recipients=lambda actor: self.sockets.get(actor, {}))
        self.desktop.gateway = SimpleNamespace(store=Receipts(self.settings.parent / "test.db"))
        self.addCleanup(self.desktop.gateway.store.db.close)
        self.state = voice._owner(self.desktop)
        self.events = []
        self.audio = asyncio.Event()
        self.hold = False
        self.incomplete = False
        self.ack_stop = True
        for p in [patch.object(voice, "_COALESCE", .01),
                  patch.object(voice, "_load_tts_pronunciation_entries", return_value=[]),
                  patch("open_llm_vtuber.conversations.single_conversation.formation_policy_digest", return_value="")]:
            p.start()
            self.addCleanup(p.stop)

    async def asyncTearDown(self):
        for task in self.state.jobs:
            task.cancel()
        await asyncio.gather(*self.state.jobs, return_exceptions=True)
        self.assertFalse(self.desktop.playback.locked())
        self.assertFalse(self.desktop.speech.locked())

    async def send_text(self, raw):
        data = json.loads(raw)
        self.events.append(data)
        request = data["request_id"]
        uid = "a" if data.get("actor") == "fixture" else "b"
        output = next(o for o in self.desktop.host.primary_outputs.values() if o.request_id == request)
        if data.get("audio"):
            self.audio.set()
            output.observe_segment(uid, request, data["segment_id"], "playing")
            if not self.hold:
                output.observe_segment(uid, request, data["segment_id"], "ended")
        if data.get("text") == "interrupt-signal" and self.ack_stop:
            for listener in output.subscribers():
                output.acknowledge(listener, request, "interrupted")
        if data["type"] == "backend-synth-complete" and not self.hold:
            output.acknowledge(uid, request, "completed", [] if self.incomplete else sorted(output.required_segments))

    async def call(self, action="status", **args):
        return await voice.voice_call(self.desktop, dict(action=action, **args), local=True)

    async def web(self, action, *, message=None, **args):
        return await voice.voice_call(self.desktop, dict(action=action, device="desktop", **args),
                                      owner=True, message=message)

    async def play(self, actor="fixture", message="おはようございます。"):
        return (await self.web("play", actor=actor, history="h", message_id="m", message=message))["receipt"]

    def bind(self, source="qt", request="q", **kwargs):
        output = PrimaryConversationOutput(self.send, lambda: self.desktop.recipients("fixture"),
                                           dict(conf_uid="fixture"))
        self.desktop.host.primary_outputs[request] = output
        output.workspace_turn_id = uuid4().hex
        return voice.bind_turn(self.desktop, output, actor="fixture", history="fixture-history",
                               source=source, request=request, **kwargs)

    async def chat(self, turn):
        return await process_single_conversation(self.ctx, turn.output, "uid", "こんにちは", session_emoji="test")

    async def drain(self):
        async def wait():
            while self.state.jobs:
                await asyncio.gather(*self.state.jobs, return_exceptions=True)
                await asyncio.sleep(0)
        await asyncio.wait_for(wait(), 2)

    def notify(self, task, status="completed", version=1, actor="fixture", **kwargs):
        voice.notify(self.desktop, actor=actor, history="h", task=task, status=status, version=version, **kwargs)

    async def test_web_is_silent_but_keeps_stream_history_and_identity(self):
        await self.call("focus", actor="peer", history="lesson")
        turn = self.bind("web")
        self.assertEqual(await self.chat(turn), "今日は晴れです。")
        self.assertEqual(self.stores.call_args.kwargs["turn_id"], turn.output.workspace_turn_id)
        self.assertEqual(self.stores.call_args.kwargs["completion"], "complete")
        self.assertEqual(self.memories.call_count, 1)
        self.assertTrue(any(e.get("display_append") for e in self.send.events))
        self.assertEqual(self.events, [])
        self.assertEqual(turn.receipt["reason"], "remote_disabled")
        self.assertEqual((await self.call())["focus"]["actor"], "peer")
        self.tts.async_generate_audio.assert_not_awaited()

    async def test_authorized_remote_explicit_focus_and_persistent_settings(self):
        for args in (dict(action="settings", remote=True), dict(action="focus", device="desktop"),
                     dict(action="settings", device="desktop", source="qt")):
            with self.assertRaises(ValueError):
                await voice.voice_call(self.desktop, args, owner=True)
        with self.assertRaises(ValueError):
            await voice.voice_call(self.desktop, dict(action="stop", device="desktop"))
        await self.web("settings", remote=True)
        await self.web("pin", actor="fixture", history="fixture-history")
        status = await self.call("focus", actor="peer", history="other")
        self.assertEqual(status["focus"]["actor"], "fixture")
        self.assertEqual(voice.DesktopVoice(self.desktop).prefs.focus, status["focus"])
        turn = self.bind("web")
        await self.chat(turn)
        self.assertEqual(turn.receipt["status"], "played")
        self.assertEqual((await self.web("unpin"))["focus"]["actor"], "peer")

    async def test_muted_override_does_not_affect_other_dialogue_or_synthesize(self):
        await self.web("policy", project="lesson", foreground="full", background="notify")
        await self.web("policy", actor="fixture", history="fixture-history", foreground="mute")
        turn = self.bind(project="lesson")
        await self.chat(turn)
        self.tts.async_generate_audio.assert_not_awaited()
        self.assertEqual(turn.receipt["decision"], "mute")
        await self.web("policy", actor="fixture", history="fixture-history", reset=True)
        other = self.bind(request="q2", project="lesson")
        self.assertEqual(other.reading, "full")
        other.finish()
        await self.web("pin", actor="peer", history="h")
        badge = self.bind(request="q3", project="lesson")
        self.assertEqual(badge.reading, "notify")
        await badge.run(voice.TTSTaskManager(), None)
        self.assertEqual((await self.call())["notifications"][0]["task"], "q3")
        self.tts.async_generate_audio.assert_not_awaited()

    async def test_manual_one_message_in_dnd_has_real_segment_receipts_and_no_model(self):
        await self.web("settings", mode="dnd")
        await self.web("policy", actor="fixture", history="h", foreground="mute", background="mute")
        queued = await self.play()
        await self.drain()
        status = await self.call()
        self.assertEqual(status["mode"], "dnd")
        row = status["receipts"][-1]
        self.assertEqual(row["speech_request_id"], queued["speech_request_id"])
        self.assertEqual(row["status"], "played")
        self.assertEqual(row["sent"], [1])
        self.assertEqual(row["synthesized"], [1])
        self.assertEqual(row["ended"], [1])
        self.assertEqual(row["heard"], "unknown")
        self.assertNotIn("おはよう", json.dumps(status, ensure_ascii=False))
        self.assertEqual(self.llm.calls, [])
        self.stores.assert_not_called()

    async def test_stop_only_cancels_voice_and_preserves_completed_turn(self):
        self.hold = True
        turn = self.bind()
        work = asyncio.create_task(self.chat(turn))
        await asyncio.wait_for(self.audio.wait(), 2)
        await self.web("stop", request="wrong")
        self.assertFalse(work.done())
        await self.web("stop", request=turn.output.request_id)
        self.assertEqual(await asyncio.wait_for(work, 2), "今日は晴れです。")
        self.assertEqual(self.stores.call_args.kwargs["completion"], "complete")
        self.assertEqual(self.memories.call_count, 1)
        self.assertEqual(turn.receipt["status"], "interrupted")
        self.assertFalse(any(e.get("text") == "interrupt-signal" for e in self.send.events))
        self.assertEqual(len(self.llm.calls), 1)

    async def test_lost_receipt_releases_next_actor_and_does_not_replay(self):
        self.incomplete = True
        await self.play()
        await self.drain()
        self.assertEqual(self.state.receipts[-1]["status"], "unconfirmed")
        self.incomplete = False
        await self.play("peer")
        await self.drain()
        self.assertEqual(self.state.receipts[-1]["status"], "played")
        self.assertEqual(self.tts.async_generate_audio.await_count, 2)

    async def test_coalescing_versions_immutable_followup_and_study_pause(self):
        await self.web("settings", mode="study")
        lesson = self.bind()
        for i, status in enumerate(["completed"] * 6 + ["running", "waiting"]):
            self.notify(str(i), status, actor="fixture" if i % 2 else "peer")
        await self.drain()
        self.assertFalse(self.state.summaries)
        lesson.finish()
        await self.drain()
        summary, = self.state.summaries
        self.assertEqual(summary["counts"], dict(completed=6, waiting=1, running=1))
        self.assertEqual(self.state.receipts[-1]["status"], "played")
        self.notify("7", "resumed", 2)
        self.notify("7", "waiting", 1)
        await self.web("read", task="0", version=1)
        self.notify("quote", expires_at=time.time() - 1)
        await self.drain()
        result = await self.web("lookup", summary_id=summary["summary_id"])
        self.assertEqual([i["task"] for i in result["items"] if i["status"] == "waiting"], ["7"])
        self.assertEqual(result["latest"][-1]["status"], "resumed")
        self.assertEqual(len((await self.call())["notifications"]), 6)
        self.assertEqual(len(self.state.summaries), 1)

    async def test_only_designated_urgent_can_interrupt(self):
        self.hold = True
        await self.web("settings", mode="focus", urgent_tasks=["alert"])
        await self.play()
        await asyncio.wait_for(self.audio.wait(), 2)
        self.notify("ordinary")
        await asyncio.sleep(.03)
        self.assertEqual(len(self.state.receipts), 1)
        self.hold = False
        self.notify("alert", actor="peer")
        await self.drain()
        self.assertEqual([r["status"] for r in self.state.receipts], ["interrupted", "played"])
        self.assertEqual(self.state.receipts[-1]["priority"], 2)

    async def test_read_during_synthesis_drops_late_audio(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def generate(**kwargs):
            started.set()
            await release.wait()
            return "late.wav"

        self.tts.async_generate_audio.side_effect = generate
        self.notify("old")
        await asyncio.wait_for(started.wait(), 2)
        await self.web("read", task="old", version=1)
        release.set()
        await self.drain()
        await asyncio.sleep(.01)
        self.assertFalse(self.audio.is_set())
        self.assertEqual(self.state.receipts[-1]["status"], "skipped")

    async def test_no_automatic_reconnect_or_new_focus_from_remote(self):
        self.sockets["fixture"].clear()
        self.notify("offline")
        turn = self.bind()
        self.sockets["fixture"]["replacement"] = self
        await self.chat(turn)
        self.notify("offline")
        self.notify("remote", source="web")
        await self.web("settings", remote=True)
        await self.drain()
        self.assertEqual(turn.receipt["reason"], "offline")
        self.tts.async_generate_audio.assert_not_awaited()

    async def test_single_saved_non_japanese_answer_uses_same_history_only(self):
        self.ctx, self.llm, _ = self.context([["今天天氣好。" + fixture.footer("今日はいい天気です。")]])
        self.assertEqual(await self.chat(self.bind("web")), "今天天氣好。")
        await self.web("play", actor="fixture", history="fixture-history", message_id="saved",
                       message="今天天氣好。")
        await self.drain()
        self.assertEqual(self.state.receipts[-1]["status"], "played")
        self.assertEqual(self.tts.async_generate_audio.await_args.kwargs["text"], "今日はいい天気です。")
        await self.play("peer", "今天天氣好。")
        await self.drain()
        self.assertNotEqual(self.state.receipts[-1]["status"], "played")
        self.assertEqual(self.tts.async_generate_audio.await_count, 1)
        self.assertEqual(len(self.llm.calls), 1)

    async def test_same_actor_new_question_retires_only_spoken_phase(self):
        self.hold = True
        turn = self.bind()
        work = asyncio.create_task(self.chat(turn))
        await asyncio.wait_for(self.audio.wait(), 2)
        await voice.before_question(self.desktop, "fixture", "q")
        self.assertEqual(await work, "今日は晴れです。")
        self.assertEqual(turn.receipt["reason"], "new_question")
        self.assertEqual(turn.receipt["status"], "interrupted")
        self.assertEqual(self.memories.call_count, 1)

    async def test_unpinned_switch_finishes_one_segment_and_retracts_next(self):
        self.hold = True
        turn = self.bind()
        output = turn.output
        manager = voice.TTSTaskManager()

        async def speak():
            for i in (1, 2):
                await manager.speak("次の例文です。", fixture.DisplayText(text=""), None,
                                    self.live2d, self.tts, output, segment_id=i)
            await voice.finalize_conversation_turn(manager, output, "uid")

        job = asyncio.create_task(turn.run(manager, speak))
        await asyncio.wait_for(self.audio.wait(), 2)
        await self.call("focus", actor="peer", history="elsewhere")
        await asyncio.sleep(.03)
        self.assertFalse(job.done())
        self.assertEqual(turn.receipt["sent"], [1])
        output.observe_segment("a", output.request_id, 1, "ended")
        await asyncio.wait_for(job, 2)
        self.assertEqual(turn.receipt["sent"], [1])
        self.assertEqual(turn.receipt["reason"], "focus_changed")

    async def test_simultaneous_manual_plays_do_not_overlap_and_missing_stop_ack_is_unknown(self):
        self.hold = True
        self.ack_stop = False
        first = await self.play()
        await asyncio.wait_for(self.audio.wait(), 2)
        await self.play("peer")
        await asyncio.sleep(.02)
        self.assertEqual(self.tts.async_generate_audio.await_count, 1)
        self.hold = False
        await asyncio.wait_for(self.web("stop", request=first["speech_request_id"]), 2)
        await self.drain()
        self.assertEqual([r["status"] for r in self.state.receipts], ["unconfirmed", "played"])

    async def test_settings_after_synthesis_and_before_dispatch_drop_stale_audio(self):
        await self.desktop.playback.acquire()
        try:
            self.notify("quote", expires_at=time.time() + .2)
            await asyncio.sleep(.3)
            self.assertEqual(self.state.receipts[-1]["status"], "synthesized")
        finally:
            self.desktop.playback.release()
        await self.drain()
        self.assertFalse(self.audio.is_set())
        self.assertEqual(self.state.receipts[-1]["reason"], "superseded")

    async def test_task_callback_rechecks_project_mute_and_ignores_model_priority(self):
        rules = dict(background="summary")
        await self.desktop.speech.acquire()
        try:
            self.notify("task", policy=lambda: rules)
            await self.state.flush
            await asyncio.sleep(0)
            self.assertEqual(self.state.active.rank, 5)
            rules["background"] = "mute"
        finally:
            self.desktop.speech.release()
        await self.drain()
        self.tts.async_generate_audio.assert_not_awaited()
        self.assertFalse(self.audio.is_set())
        with self.assertRaises(ValueError):
            await self.web("settings", urgent_tasks="task")

    async def test_dnd_denies_automatic_urgent_and_duplicate_versions(self):
        await self.web("settings", mode="dnd", urgent_tasks=["u"])
        self.notify("u")
        await self.web("settings", mode="daily")
        self.notify("u")
        await self.drain()
        self.assertFalse(self.state.summaries)
        self.assertFalse(self.audio.is_set())
        with self.assertRaisesRegex(ValueError, "CONFLICT"):
            await self.web("read", task="u", version=2)

    async def test_gateway_saved_message_owner_idempotent_retry_and_spoof_rejection(self):
        gateway = object.__new__(Gateway)
        gateway.desktop = self.desktop
        gateway.store = self.desktop.gateway.store
        self.desktop.workspace.configurations = lambda: {"fixture": self.ctx}
        args = dict(action="play", device="desktop", actor="fixture", history="h", message_id="one")
        command = dict(op="ai.voice", id=str(uuid4()), args=args)
        rows = [dict(role="human", message_id="human", content="do not read"),
                dict(role="ai", message_id="one", content="こんにちは。", completion="complete")]
        with patch.object(gateway, "project", return_value=None), patch(
                "open_llm_vtuber.agent_workspace.gateway.timeline", return_value=rows):
            first = await gateway.call(command)
            await self.drain()
            self.assertEqual(first, await gateway.call(command))
            for bad in (dict(source="qt"), dict(local=True), dict(message_id="human"), dict(device="other")):
                with self.assertRaises(WorkError):
                    await gateway.call(dict(command, id=str(uuid4()), args=dict(args, **bad)))
        self.assertEqual(self.tts.async_generate_audio.await_count, 1)
        self.assertEqual(self.tts.async_generate_audio.await_args.kwargs["text"], "こんにちは。")

    async def test_pinned_actor_keeps_playing_across_switch_and_next_actor_waits(self):
        await self.web("pin", actor="fixture", history="fixture-history")
        self.hold = True
        turn = self.bind()
        job = asyncio.create_task(self.chat(turn))
        await asyncio.wait_for(self.audio.wait(), 2)
        await self.call("focus", actor="peer", history="h")
        self.notify("ordinary", actor="peer")
        await self.drain()
        self.assertIs(self.state.active, turn)
        self.assertEqual(self.tts.async_generate_audio.await_count, 1)
        self.hold = False
        turn.output.observe_segment("a", turn.output.request_id, 1, "ended")
        turn.output.acknowledge("a", turn.output.request_id, "completed", [1])
        await asyncio.wait_for(job, 2)
        await self.drain()
        self.assertEqual([r["status"] for r in self.state.receipts], ["played", "played"])
        self.assertEqual((await self.web("unpin"))["focus"]["actor"], "peer")

    async def test_device_policy_modes_and_watched_priority(self):
        for mode in ("daily", "focus", "game", "study", "remote", "dnd"):
            await self.web("settings", mode=mode, urgent_tasks=["urgent"], watched_tasks=["watch"])
            prefs = self.state.prefs
            event = dict(actor="peer", history="h", project="p", kind="task", source="local")
            self.assertEqual(prefs.decide(dict(event, task="urgent"))[1], 0 if mode == "dnd" else 2)
            self.assertEqual(prefs.decide(dict(event, task="watch"))[1], 4 if mode in ("daily", "study") else 0)
            self.assertEqual(prefs.decide(dict(event, task="other"))[1], 5 if mode in ("daily", "study") else 0)
            self.assertEqual(prefs.decide(dict(event, task="urgent", source="web"))[1], 0)
        await self.web("settings", mode="daily", background_enabled=False)
        self.notify("urgent")
        await self.drain()
        self.tts.async_generate_audio.assert_not_awaited()

    async def test_original_workspace_speak_uses_same_gate_and_pet_ack(self):
        self.desktop.host.current_conversation_tasks = {}
        workspace = self.desktop.workspace
        workspace.speaking = {}
        workspace.audio_dispatched = Mock()
        workspace.playback_changed = Mock()
        self.ctx.persona = SimpleNamespace(expression=lambda _: "")
        step = dict(job="work", seq=1, attempt="one")
        item = dict(locale="ja-JP", text="結果を確認します。", speech="結果を確認します。")
        result = await voice.present(self.desktop, "fixture", step, item, 0)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.state.receipts[-1]["status"], "played")
        workspace.audio_dispatched.assert_called_once_with("work", 1)
        self.assertFalse(workspace.speaking)
        await self.web("settings", mode="dnd")
        skipped = await voice.present(self.desktop, "fixture", dict(step, attempt="two"), item, 0)
        self.assertEqual(skipped["status"], "skipped")
        self.assertEqual(self.tts.async_generate_audio.await_count, 1)

    async def test_failed_synthesis_releases_voice_and_retry_never_repeats_chat(self):
        self.tts.async_generate_audio.return_value = None
        turn = self.bind()
        result = await self.chat(turn)
        self.assertEqual(result, "今日は晴れです。")
        self.assertEqual(turn.receipt["status"], "failed")
        self.assertEqual(turn.receipt["sent"], [])
        self.tts.async_generate_audio.return_value = "fixture.wav"
        await self.web("play", actor="fixture", history="fixture-history", message_id="saved", message=result)
        await self.drain()
        self.assertEqual(len(self.llm.calls), 1)
        self.assertEqual(self.state.receipts[-1]["status"], "played")

    async def test_superseded_batch_rebuilt_before_delivery_only(self):
        await self.desktop.speech.acquire()
        try:
            self.notify("first")
            self.notify("second", "waiting")
            await self.state.flush
            await asyncio.sleep(0)
            self.notify("second", "resumed", 2)
        finally:
            self.desktop.speech.release()
        await self.drain()
        self.assertEqual(self.tts.async_generate_audio.await_count, 1)
        self.assertEqual(self.state.summaries[-1]["counts"], {"completed": 1})
        self.assertEqual(self.state.summaries[-1]["status"], "played")
        self.assertEqual(self.state.summaries[0]["status"], "skipped")
