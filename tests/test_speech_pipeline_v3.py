"""Replay provider shapes through Chat, BasicMemoryAgent, queue and finalization."""
import base64
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_speech_semantic_alignment as f

DISPLAY = "今天辛苦了，早點休息吧。"
JA = "お疲れさま。今日は早めに休もうね。"


def cases():
    bad = f.lane([f.anchor("1", "辛苦")], [f.segment(JA, "1")])
    stale = f.lane([f.anchor("a", "昨天")], [f.segment(JA, "a")])
    yield "legacy", f.footer(f.lane(speech=[f.segment(JA)])), None
    yield "compact", f.footer(dict(speech=JA, emotion="smirk")), None
    yield "missing", "", JA
    yield "missing_technical", "", JA + "\nhttps://example.test/doc"
    yield "missing_invalid_anchor", "", json.dumps(bad)
    yield "missing_anchor_source", f.footer(stale), json.dumps(stale)
    yield "malformed", f.SPEECH_LANE_V2_MARKER + "{broken", JA
    yield "technical", f.footer(f.lane(speech=[f.segment("詳しくは https://example.test")])), JA
    yield "emotion", f.footer(f.lane(speech=[f.segment(JA)], emotion=["joy"])), None
    yield "technical_object", "", json.dumps(f.lane(speech=[f.segment(JA + "\nhttps://example.test")]))
    yield "schema", f.footer(dict(speech=[dict(text=JA)], extra="private-test")), None
    yield "plain_footer", f.SPEECH_LANE_V2_MARKER + "\n" + JA, None


class Replay(unittest.IsolatedAsyncioTestCase):
    context = f.v1.ConversationTests.context
    run_turn = f.v1.ConversationTests.run_turn

    def setUp(self):
        f.v1.ConversationTests.setUp(self)
        sink = patch("open_llm_vtuber.conversations.single_conversation.log_speech_failures")
        self.failure_log = sink.start()
        self.addCleanup(sink.stop)

    async def test_chat_shapes(self):
        for name, suffix, repair in cases():
            with self.subTest(name=name):
                self.send.events.clear()
                self.stores.reset_mock()
                self.memories.reset_mock()
                self.tts.async_generate_audio.reset_mock()
                turns = [list(DISPLAY + suffix)]
                if repair:
                    turns.append([repair])
                ctx, llm, _ = self.context(turns)
                self.assertEqual(await self.run_turn(ctx, "I'm tired，今天好累"), DISPLAY)
                self.assertEqual(self.memories.call_count, 1)
                self.assertEqual(self.stores.call_count, 2)
                self.assertEqual(self.memories.call_args.args[3]["assistant_text"], DISPLAY)
                self.assertEqual(self.stores.call_args.kwargs["content"], DISPLAY)
                self.assertEqual(ctx.agent_engine._memory[-1]["content"], DISPLAY)
                self.assertNotIn("KURO_SPEECH", repr(self.send.events))
                self.assertNotIn("private-test", repr(self.send.events))
                audio = "".join(i.kwargs["text"] for i in self.tts.async_generate_audio.await_args_list)
                status = [e["status"] for e in self.send.events if e["type"] == "speech-status"]
                self.assertEqual(audio, JA)
                self.assertEqual(status[-1], "completed")
                self.assertEqual(len(llm.calls), 1 + (name in {"missing", "missing_technical", "technical_object", "missing_invalid_anchor", "malformed", "technical"}))
                if len(llm.calls) == 2:
                    self.assertIsNone(llm.calls[-1]["tools"])
                    self.assertNotIn("kuro.speech-lanes", llm.calls[-1]["system"])
                if name in {"compact", "emotion"}:
                    expected = "smirk" if name == "compact" else "neutral"
                    self.assertIn(expected, [e["emotion"] for e in self.send.events if e["type"] == "emotion"])

    async def test_summary_ignores_incidental_values_and_keeps_condition(self):
        display = "價格100.5，停損95。資料過期，不能下單。\n參考價格105，診斷耗時23秒。"
        speech = "価格は100.5、損切りは95。データが古いので注文できません。"
        ctx, llm, _ = self.context([[display + f.footer(dict(speech=speech))]])
        self.assertEqual(await self.run_turn(ctx), display)
        self.assertEqual(len(llm.calls), 1)
        self.assertEqual("".join(i.kwargs["text"] for i in self.tts.async_generate_audio.await_args_list), speech)

    async def test_character_counts_survive_translation_without_licensing_unrelated_numbers(self):
        for display, speech in (("我看不到剛才那兩個字。", "さっきの2文字が見えない。"),
                                ("請用四字標題。", "４文字のタイトルにしよう。"),
                                ("上限是十二個字。", "上限は十二文字です。")):
            with self.subTest(display=display):
                self.tts.async_generate_audio.reset_mock()
                ctx, llm, _ = self.context([[display + f.footer(dict(speech=speech))]])
                self.assertEqual(await self.run_turn(ctx), display)
                self.assertEqual(len(llm.calls), 1)
                self.assertEqual("".join(i.kwargs["text"] for i in self.tts.async_generate_audio.await_args_list), speech)
        for bad in ("さっきの3文字です。", "さっきの三文字です。", "2円です。", "2です。",
                    "価格は2です。", "2パーセントです。", "2文字、あと2秒。"):
            with self.subTest(bad=bad):
                self.tts.async_generate_audio.reset_mock()
                ctx, _, _ = self.context([["兩個字。" + f.footer(dict(speech=bad))], [bad]])
                await self.run_turn(ctx)
                self.tts.async_generate_audio.assert_not_awaited()

    async def test_bad_numbers_and_limitations_never_play(self):
        for speech in ("価格は95、損切りは100.5です。", "価格は100.5、損切りは90です。",
                       "価格は100.5、損切りは95です。注文できます。", "価格は100.5、損切りは95です。"):
            with self.subTest(speech=speech):
                display = "價格100.5，停損95。不能下單。"
                ctx, _, _ = self.context([[display + f.footer(dict(speech=speech))], [speech]])
                await self.run_turn(ctx)
                self.tts.async_generate_audio.assert_not_awaited()

    async def test_recovery_does_not_repeat_tool_or_convert_failure_to_success(self):
        call = f.v1.ToolCallObject(id="attempt", function=f.v1.ToolCallFunctionObject(
            name="fixture_read", arguments="{}"))
        display = "操作失敗，尚未驗證。"
        ctx, llm, executor = self.context([[[call]], [display], ["操作は成功しました。"]], tools=True)
        attempts = []

        async def execute(**kwargs):
            attempts.extend(item.id for item in kwargs["tool_calls"])
            yield dict(type="tool_call_status", status="failed", tool_name="fixture_read",
                       tool_id="attempt", content="failed")
            yield dict(type="final_tool_results",
                       results=[dict(role="tool", tool_call_id="attempt", content="failed")])

        executor.execute_tools = execute
        with patch("open_llm_vtuber.conversations.single_conversation._store_tool_status_event"):
            self.assertEqual(await self.run_turn(ctx), display)
        self.assertEqual(attempts, ["attempt"])
        self.assertEqual(len(llm.calls), 3)
        self.assertIsNone(llm.calls[-1]["tools"])
        self.assertEqual(self.memories.call_count, 1)
        self.assertEqual(self.stores.call_args.kwargs["content"], display)
        text = "".join(i.kwargs["text"] for i in self.tts.async_generate_audio.await_args_list)
        self.assertNotIn("成功", text)
        self.assertIn("失敗", text)
        self.assertEqual([e["status"] for e in self.send.events if e["type"] == "speech-status"][-1], "partial")

    async def test_missing_footer_after_mail_read_recovers_through_pet_once(self):
        from test_central_voice_client import client, health_response, audio_response
        from open_llm_vtuber.utils.stream_audio import prepare_audio_payload
        from open_llm_vtuber.conversations.primary_output import PrimaryConversationOutput

        display = "信件寫了10%和25%。\nhttps://example.test/info"
        spoken = "メールには10％と25％と書いてあります。"
        calls = [f.v1.ToolCallObject(id=name, function=f.v1.ToolCallFunctionObject(
            name=name, arguments="{}")) for name in ("search_recent", "get_message_detail")]
        ctx, llm, executor = self.context([[calls], [display], [spoken + "\nhttps://example.test/info"]], tools=True)
        attempts, audio = [], []

        async def execute(**kwargs):
            results = []
            for item in kwargs["tool_calls"]:
                attempts.append(item.id)
                yield dict(type="tool_call_status", status="completed", tool_name=item.id,
                           tool_id=item.id, content="ok")
                results.append(dict(role="tool", tool_call_id=item.id, content="ok"))
            yield dict(type="final_tool_results", results=results)

        async def receive(raw):
            event = json.loads(raw)
            if event.get("audio"):
                audio.append(event)
            if event["type"] == "backend-synth-complete":
                self.send.acknowledge("pet", event["request_id"], "completed",
                                      [item["segment_id"] for item in audio])

        executor.execute_tools = execute
        ctx.tts_engine = client.TTSEngine(voice_id="kuro", text_lang="ja")
        ui = self.send
        self.send = PrimaryConversationOutput(ui, lambda: {"pet": SimpleNamespace(send_text=receive)})
        with (
            patch("open_llm_vtuber.conversations.single_conversation._store_tool_status_event"),
            patch("open_llm_vtuber.conversations.tts_manager.prepare_audio_payload", prepare_audio_payload),
            patch.object(ctx.tts_engine, "generate_cache_file_name", return_value=str(Path(self.temp.name) / "mail.wav")),
            patch.object(client.requests, "get", return_value=health_response()),
            patch.object(client.requests, "post", return_value=audio_response()) as post,
        ):
            self.assertEqual(await self.run_turn(ctx), display)
        self.assertEqual(attempts, ["search_recent", "get_message_detail"])
        self.assertEqual(len(llm.calls), 3)
        self.assertIsNone(llm.calls[-1]["tools"])
        self.assertEqual(self.stores.call_args.kwargs["content"], display)
        self.assertEqual(self.memories.call_count, 1)
        recovery = self.failure_log.call_args.kwargs["recovery"]
        self.assertEqual((recovery["state"], recovery["attempts"]), ("semantic_unverified", 1))
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs["json"]["text"], spoken)
        self.assertEqual(len(audio), 1)
        self.assertEqual(base64.b64decode(audio[0]["audio"])[:4], b"RIFF")
        self.assertEqual(audio[0]["request_id"], self.send.request_id)
        self.assertEqual([e["status"] for e in ui.events if e["type"] == "speech-status"][-1], "completed")

    async def test_invalid_prose_after_attachment_is_still_blocked_and_explained(self):
        display = "進度是25%。"
        ctx, llm, _ = self.context([[display], ["進捗は26％です。\nhttps://example.test"]])
        self.assertEqual(await self.run_turn(ctx), display)
        self.assertEqual(len(llm.calls), 2)
        self.tts.async_generate_audio.assert_not_awaited()
        rejected = self.failure_log.call_args.args[0][-1]
        self.assertEqual(rejected.state, "technical_payload")
        self.assertEqual(rejected.details["prose_issue"], "unbacked_number")
        self.assertEqual(self.failure_log.call_args.kwargs["recovery"]["last_attempt_state"], "unbacked_number")

    async def test_percentage_forms_keep_sign_and_required_value(self):
        for display, speech, accepted in (
            ("進度是25%。", "進捗は２５パーセントです。", True),
            ("變化是-25％。", "変化は25％です。", False),
            ("進度是25％。", "進捗を見てね。", False),
            ("進度是25%。", "進捗は26％です。", False),
        ):
            with self.subTest(speech=speech):
                self.tts.async_generate_audio.reset_mock()
                ctx, llm, _ = self.context([[display + f.footer(dict(speech=speech))], [speech]])
                self.assertEqual(await self.run_turn(ctx), display)
                self.assertEqual(len(llm.calls), 1 if accepted else 2)
                self.assertEqual(self.tts.async_generate_audio.await_count, int(accepted))

    async def test_no_lane_event_still_uses_completed_display(self):
        ctx, llm, _ = self.context([[DISPLAY], [JA]])
        original = ctx.agent_engine.chat

        async def drop_lane(*args, **kwargs):
            async for event in original(*args, **kwargs):
                if not isinstance(event, dict) or event.get("type") != "speech_lane":
                    yield event

        ctx.agent_engine.chat = drop_lane
        self.assertEqual(await self.run_turn(ctx), DISPLAY)
        self.assertEqual(len(llm.calls), 2)
        self.assertTrue(self.tts.async_generate_audio.await_count)

    async def test_technical_condition_and_unbacked_units_are_not_spliced(self):
        for display, bad in (("停損95美元。", "損切りは95円です。"),
                             ("等待30分鐘。", "30秒だけ待ってね。"),
                             ("請檢查。", "実行するには\nhttps://example.test\nを使います。")):
            with self.subTest(display=display):
                ctx, _, _ = self.context([[display], [bad]])
                await self.run_turn(ctx)
                self.tts.async_generate_audio.assert_not_awaited()

    async def test_bad_text_type_cannot_abort_display_or_recovery(self):
        value = f.lane(speech=[f.segment({"bad": "value"})])
        ctx, _, _ = self.context([[DISPLAY + f.footer(value)], [JA]])
        self.assertEqual(await self.run_turn(ctx), DISPLAY)
        self.assertTrue(self.tts.async_generate_audio.await_count)

    async def test_stock_notice_is_not_completion(self):
        from open_llm_vtuber.conversations.speech_presentation import SPEECH_POLICY_DETAIL_ITEMS_JA
        ctx, _, _ = self.context([[DISPLAY + f.footer(dict(speech=SPEECH_POLICY_DETAIL_ITEMS_JA))]])
        await self.run_turn(ctx)
        statuses = [e["status"] for e in self.send.events if e["type"] == "speech-status"]
        self.assertEqual(statuses[-1], "fallback")

    async def test_private_guard_readback_preserves_metadata_error_and_usable_repair(self):
        bad = f.lane([f.anchor("1", "辛苦")], [f.segment(JA, "1")])
        ctx, _, _ = self.context([[DISPLAY], [json.dumps(bad)]])
        await self.run_turn(ctx)
        self.failure_log.assert_called_once()
        record = self.failure_log.call_args
        self.assertEqual([item.state for item in record.args[0]], ["missing", "invalid_anchor"])
        self.assertEqual(record.args[0][-1].raw, json.dumps(bad))
        self.assertEqual(record.kwargs["recovery"]["state"], "semantic_unverified")
        self.assertEqual(record.kwargs["recovery"]["attempts"], 1)
        self.assertNotIn("source_ids", repr(self.send.events))

    async def test_silent_does_not_reenter_renderer(self):
        ctx, llm, _ = self.context([[DISPLAY + f.footer(f.lane())], [JA]])
        await self.run_turn(ctx)
        self.assertEqual(len(llm.calls), 1)
        self.tts.async_generate_audio.assert_not_awaited()
        self.failure_log.assert_not_called()
