"""Playback progress and final receipts belong to the renderer that got the audio."""
import asyncio
import json
import unittest
from unittest.mock import AsyncMock

import launcher_qt  # noqa: F401
from open_llm_vtuber.websocket_handler import PrimaryConversationOutput


class PlaybackReceipts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = {"first": AsyncMock()}
        self.states = []
        self.stream = PrimaryConversationOutput(AsyncMock(), lambda: self.channel,
                                                {"conf_uid": "fixture"}, on_playback=self.states.append)

    async def audio(self, segment):
        await self.stream(json.dumps(dict(type="audio", audio="fixture", segment_id=segment)))

    async def finish(self):
        await self.stream(json.dumps(dict(type="backend-synth-complete")))

    async def result(self):
        return await asyncio.wait_for(self.stream.wait_for_playback(), .5)

    def check(self, name, status="completed", *, ended=(1,)):
        self.stream.acknowledge(name, self.stream.request_id, status, list(ended))

    def phase(self, name, segment, phase):
        self.stream.observe_segment(name, self.stream.request_id, segment, phase)

    async def test_only_verified_playback_reaches_the_corresponding_qt_role(self):
        from unittest.mock import Mock
        from kuro_launcher.qt_web_adapter import QtOwnerAdapter
        from web_candidate_fixtures import ChatFixture

        chat = ChatFixture()
        scope = dict(zip(("client_uid", "conf_uid", "context_id", "history_uid"), chat.history_identity()))
        view = QtOwnerAdapter(Mock(), chat, lambda work, done: done(work()), window_action=Mock())
        progress = []

        async def receive(raw):
            event = json.loads(raw)
            if event["type"] == "speech-playback":
                progress.append(event)
            view.receive(event)

        self.stream = PrimaryConversationOutput(receive, lambda: self.channel, scope)
        await self.stream(json.dumps(dict(type="control", text="conversation-chain-start", turn_id="now")))
        await self.stream(json.dumps(dict(type="speech-status", status="preparing")))
        self.assertEqual(view.state, "processing")
        await self.stream(json.dumps(dict(type="control", text="audio-play-start")))
        self.assertEqual(view.state, "processing")
        await self.audio(1)
        self.assertEqual(view.state, "processing")
        key = self.stream.request_id
        for uid, request, segment in (("other", key, 1), ("first", "late", 1), ("first", key, 2)):
            self.stream.observe_segment(uid, request, segment, "playing")
        self.assertFalse(progress)
        self.stream.observe_segment("first", key, 1, "playing")
        await asyncio.sleep(0)
        self.assertEqual(view.state, "speaking")
        self.stream.observe_segment("first", key, 1, "playing")
        self.stream.observe_segment("first", key, 1, "ended")
        await asyncio.sleep(0)
        self.assertEqual(view.state, "processing")
        self.assertEqual([e["playing"] for e in progress], [True, False])
        self.assertEqual(progress[0]["conversation_scope"], scope)
        for overrides in ({"turn_id": "old"}, {"speech_request_id": "old"},
                          {"conversation_scope": {**scope, "conf_uid": "other"}}):
            view.receive({**progress[0], **overrides})
            self.assertEqual(view.state, "processing")
        await self.finish()
        self.check("first")
        self.assertEqual((await self.result())["status"], "completed")
        await self.stream(json.dumps(dict(type="control", text="conversation-chain-end")))
        view.receive(progress[0])
        self.assertEqual(view.state, "idle")
        self.assertFalse(any("speech-playback" in args.args[0] for args in self.channel["first"].send_text.await_args_list))

    async def test_slow_qt_does_not_stall_receipts_or_keep_speaking_after_disconnect(self):
        waiting, release, updates = asyncio.Event(), asyncio.Event(), []

        async def receive(raw):
            event = json.loads(raw)
            if event["type"] == "speech-playback":
                updates.append(event["playing"])
                waiting.set()
                await release.wait()

        self.stream = PrimaryConversationOutput(receive, lambda: self.channel, {"client_uid": "qt"})
        await self.stream(json.dumps(dict(type="control", text="conversation-chain-start", turn_id="now")))
        await self.audio(1)
        await self.audio(2)
        self.phase("first", 1, "playing")
        await asyncio.wait_for(waiting.wait(), .5)
        self.phase("first", 1, "ended")
        self.phase("first", 2, "playing")
        await self.finish()
        self.stream.disconnect("first")
        result = await self.result()
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["missing_segments"], [2])
        self.assertEqual(updates, [True])
        waiting.clear()
        release.set()
        await asyncio.wait_for(waiting.wait(), .5)
        self.assertEqual(updates, [True, False])

    async def test_lost_renderer_skips_only_generation_that_has_not_started(self):
        from open_llm_vtuber.conversations.tts_manager import TTSTaskManager
        manager = TTSTaskManager()
        started, release = asyncio.Event(), asyncio.Event()

        async def accepted(engine, text):
            started.set()
            await release.wait()
            return None

        manager._generate_audio = AsyncMock(side_effect=accepted)
        self.addCleanup(manager.clear)
        await self.audio(1)
        for index in (2,3):
            await manager.speak("仍在講話", {}, None, None, None, self.stream, segment_id=index)
        await asyncio.wait_for(started.wait(), 1)
        self.stream.disconnect("first")
        self.channel["new"] = AsyncMock()
        self.assertTrue(self.stream.audio_route_lost)
        release.set()
        await asyncio.wait_for(asyncio.gather(*manager.task_list), 1)
        await asyncio.wait_for(manager._payload_queue.join(), 1)
        self.assertEqual(manager._generate_audio.await_count, 1)
        self.assertEqual(manager.failed_segments, {2,3})
        self.assertEqual(manager._next_sequence_to_send, 2)
        self.assertEqual(self.channel["new"].send_text.await_count, 0)

    async def test_new_listener_may_join_before_audio_and_surviving_listener_can_finish(self):
        self.channel.clear()
        self.assertFalse(self.stream.audio_route_lost)
        self.channel.update(a=AsyncMock(), b=AsyncMock())
        await self.audio(1)
        self.stream.disconnect("a")
        self.assertFalse(self.stream.audio_route_lost)
        await self.audio(2)
        self.assertEqual(self.channel["b"].send_text.await_count, 2)
        await self.finish()
        self.check("b", ended=(1,2))
        self.assertEqual((await self.result())["status"], "unavailable")

    async def test_timeout_seals_receipt_and_resets_speaking_state(self):
        await self.audio(1)
        await self.finish()
        self.phase("first", 1, "playing")
        self.stream.playback_progress.wait = AsyncMock(side_effect=asyncio.TimeoutError)
        result = await self.stream.wait_for_playback()
        self.assertEqual((result["status"], result["missing_segments"]), ("timeout", [1]))
        self.phase("first", 1, "ended")
        self.check("first", "failed", ended=())
        self.stream.disconnect("first")
        self.assertTrue(self.stream.completed.is_set())
        self.assertEqual(self.states, [True, False])
        self.assertEqual(await self.result(), result)

    async def test_bad_progress_cannot_end_the_connection_or_change_the_result(self):
        await self.audio(1)
        self.phase("first", 1, {})
        self.check("first", [])
        await self.finish()
        self.check("first", ["completed"])
        self.assertFalse(self.stream.completed.is_set())
        self.check("first")
        self.assertEqual((await self.result())["status"], "completed")
        self.assertEqual(self.states, [])

    async def test_disconnect_after_receipt_does_not_undo_a_confirmed_playback(self):
        await self.audio(1)
        await self.finish()
        self.check("first")
        self.stream.disconnect("first")
        report = await self.result()
        self.assertEqual((report["status"], report["missing_segments"]), ("completed", []))

    async def test_replacement_does_not_play_the_end_of_an_old_request(self):
        await self.audio(1)
        self.phase("first", 1, "playing")
        self.phase("first", 1, "ended")
        self.stream.disconnect("first")
        self.channel.pop("first")
        self.channel["new"] = AsyncMock()
        self.phase("new", 1, "playing")
        await self.audio(2)
        self.check("new", "interrupted")
        await self.finish()
        self.check("new", ended=(1,2))
        new_audio = [p for call in self.channel["new"].send_text.await_args_list
                     if (p := json.loads(call.args[0])).get("audio")]
        self.assertEqual(new_audio, [])
        self.assertEqual(self.states, [True,False])
        report = await self.result()
        self.assertEqual((report["status"], report["missing_segments"]), ("unavailable", [2]))

    async def test_extra_connection_does_not_invalidate_existing_listener(self):
        await self.audio(1)
        self.channel["new"] = AsyncMock()
        await self.finish()
        self.check("first")
        self.assertEqual((await self.result())["status"], "completed")

    async def test_failed_transmission_cannot_resume_halfway_through_a_turn(self):
        self.channel["first"].send_text.side_effect = ConnectionError()
        await self.audio(1)
        self.channel["first"].send_text.side_effect = None
        self.channel["first"].send_text.reset_mock()
        await self.audio(2)
        await self.finish()
        self.assertFalse(any(json.loads(call.args[0]).get("audio")
                             for call in self.channel["first"].send_text.await_args_list))
        self.assertEqual((await self.result())["missing_segments"], [1, 2])

    async def test_disconnect_while_waiting_for_other_listener_preserves_acked_state(self):
        self.channel["other"] = AsyncMock()
        await self.audio(1)
        await self.finish()
        self.check("first")
        self.stream.disconnect("first")
        self.check("other")
        self.assertEqual((await self.result())["status"], "completed")
