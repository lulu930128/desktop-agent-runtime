"""Shared desktop inference and playback may overlap, never two audio streams."""
import asyncio
import json
import unittest

import launcher_qt  # noqa: F401
from open_llm_vtuber.conversations.conversation_utils import finalize_conversation_turn
from open_llm_vtuber.conversations.tts_manager import TTSTaskManager


class Presentation:
    def __init__(self):
        self.playing = asyncio.Event()
        self.ended = asyncio.Event()
        self.synthesized = asyncio.Event()
        self.dispatched = asyncio.Event()
        self.audio = []

    async def __call__(self, raw):
        message = json.loads(raw)
        if message.get("audio"):
            self.audio.append(message["audio"])
            self.playing.set()

    async def wait_for_playback(self):
        await self.ended.wait()
        return {"status":"completed"}


class DesktopSpeechTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine, self.playback = asyncio.Lock(), asyncio.Lock()
        self.active = []

    def start(self, peer, audio=True):
        async def produce(manager):
            peer.synthesized.set()
            manager.audio_output_count = int(audio)
            if audio:
                await manager._payload_queue.put((dict(type="audio", audio="one"), 0))
                await manager._payload_queue.put((dict(type="audio", audio="two"), 1))
            else:
                manager.failed_segments.add(1)
        async def run():
            await self.engine.acquire()
            manager = TTSTaskManager()
            manager.use_desktop_voice(self.engine, self.playback, peer.dispatched.set)
            try:
                manager._sender_task = asyncio.create_task(manager._process_payload_queue(peer))
                manager.task_list.append(asyncio.create_task(produce(manager)))
                await finalize_conversation_turn(manager, peer, "uid")
            finally:
                manager.clear()
        task = asyncio.create_task(run())
        self.active.append(task)
        return task

    async def asyncTearDown(self):
        for task in self.active:
            task.cancel()
        await asyncio.gather(*self.active,return_exceptions=True)
        self.assertFalse(self.engine.locked())
        self.assertFalse(self.playback.locked())

    async def test_generation_overlaps_after_dispatch_and_playback_stays_fifo(self):
        a, b, c = Presentation(), Presentation(), Presentation()
        self.start(a)
        await asyncio.wait_for(a.dispatched.wait(),1)
        self.start(b)
        await asyncio.wait_for(b.synthesized.wait(),1)
        self.start(c)
        await asyncio.sleep(0)
        self.assertEqual(a.audio, ["one","two"])
        self.assertFalse(b.playing.is_set())
        self.assertFalse(c.synthesized.is_set())
        a.ended.set()
        await asyncio.wait_for(c.synthesized.wait(),1)
        self.assertEqual(b.audio, ["one","two"])
        self.assertFalse(c.playing.is_set())
        b.ended.set()
        c.ended.set()
        await asyncio.wait_for(asyncio.gather(*self.active),1)
        self.assertEqual(c.audio, ["one","two"])

    async def test_prepared_wait_links_the_exact_request_without_logging_audio_or_errors(self):
        from loguru import logger
        from uuid import uuid4
        mark = uuid4().hex
        manager = TTSTaskManager()
        manager.speech_metrics["request_id"] = "private text"
        self.assertEqual(manager._request_tag(), "unbound")
        manager.speech_metrics["request_id"] = mark
        await self.engine.acquire()
        await self.playback.acquire()
        manager.use_desktop_voice(self.engine, self.playback)
        observed = []
        pending = asyncio.Event()
        def record(row):
            observed.append(row.record["message"])
            if "tts_playback_wait" in observed[-1]:
                pending.set()
        log = logger.add(record, level="INFO")
        async def reject(raw):
            raise RuntimeError("private provider response")
        try:
            manager._sender_task = asyncio.create_task(manager._process_payload_queue(reject))
            await manager._payload_queue.put((dict(type="audio", audio="private speech", segment_id=7), 0))
            await asyncio.wait_for(pending.wait(), 1)
            self.assertEqual(manager._next_sequence_to_send, 0)
            self.playback.release()
            await asyncio.wait_for(manager._payload_queue.join(),1)
            self.assertEqual(manager.failed_segments, {7})
            self.assertTrue(any("tts_playback_wait" in m and mark in m for m in observed))
            self.assertTrue(any("RuntimeError" in m and mark in m for m in observed))
            self.assertFalse(any("private" in m for m in observed))
        finally:
            manager.clear()
            await asyncio.gather(manager._sender_task,return_exceptions=True)
            logger.remove(log)

    async def test_cancel_waiting_speaker_and_interrupt_current(self):
        a, b, c = Presentation(), Presentation(), Presentation()
        first = self.start(a)
        await asyncio.wait_for(a.dispatched.wait(),1)
        waiting = self.start(b)
        await asyncio.wait_for(b.synthesized.wait(),1)
        waiting.cancel()
        await asyncio.gather(waiting,return_exceptions=True)
        last = self.start(c)
        await asyncio.wait_for(c.synthesized.wait(),1)
        first.cancel()
        await asyncio.wait_for(c.playing.wait(),1)
        c.ended.set()
        await asyncio.wait_for(last,1)
        self.assertFalse(b.audio)
        self.assertEqual(c.audio, ["one","two"])

    async def test_failed_generation_never_releases_another_presentations_lock(self):
        a, b = Presentation(), Presentation()
        self.start(a)
        await asyncio.wait_for(a.dispatched.wait(),1)
        await asyncio.wait_for(self.start(b,audio=False),1)
        self.assertFalse(b.audio)
        self.assertFalse(b.dispatched.is_set())
        self.assertTrue(self.playback.locked())
        a.ended.set()
        await asyncio.wait_for(asyncio.gather(*self.active),1)

class RendererProgressTests(unittest.TestCase):
    def setUp(self):
        from open_llm_vtuber.websocket_handler import PrimaryConversationOutput
        self.states = []
        self.output = PrimaryConversationOutput(None, lambda: {"owner":None},
                                                 on_playback=self.states.append)
        self.output.required_segments.update({1,2})

    def test_only_current_playback_marks_work_as_speaking(self):
        stream = self.output
        stream.observe_segment("owner", "old", 1, "playing")
        stream.observe_segment("other", stream.request_id, 1, "playing")
        stream.observe_segment("owner", stream.request_id, 3, "playing")
        self.assertEqual(self.states, [])
        for segment, phase in [(1,"playing"), (1,"playing"), (2,"playing"), (1,"ended"), (1,"playing")]:
            stream.observe_segment("owner", stream.request_id, segment, phase)
        self.assertEqual(self.states, [True])
        stream.observe_segment("owner", stream.request_id, 2, "ended")
        stream.observe_segment("owner", stream.request_id, 2, "playing")
        self.assertEqual(self.states, [True,False])

    def test_disconnect_without_an_end_event_clears_the_transient_badge(self):
        stream = self.output
        stream.delivered_audio["owner"] = 1
        stream.observe_segment("owner", stream.request_id, 1, "playing")
        stream.disconnect("owner")
        stream.observe_segment("owner", stream.request_id, 2, "playing")
        self.assertEqual(self.states, [True,False])

    def test_interruption_before_synthesis_finishes_never_revives(self):
        stream = self.output
        stream.observe_segment("owner", stream.request_id, 1, "playing")
        stream.acknowledge("owner", stream.request_id, "interrupted")
        stream.observe_segment("owner", stream.request_id, 2, "playing")
        self.assertEqual(self.states, [True,False])
