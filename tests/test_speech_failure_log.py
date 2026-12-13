"""Read back synthetic failures through the production Conversation speech path."""

import asyncio
import json
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

import test_speech_semantic_alignment as fixtures
from loguru import logger
from open_llm_vtuber.conversations import speech_failure_log
from open_llm_vtuber.conversations.speech_presentation import SpeechLaneParser, SPEECH_LANE_V2_MARKER


DISPLAY = "畫面有合成測試說明。"
SPOKEN = "テストの説明は画面にあります。"
VALID = fixtures.lane(speech=[fixtures.segment(SPOKEN)])


class SpeechFailureLogTests(unittest.IsolatedAsyncioTestCase):
    context = fixtures.v1.ConversationTests.context
    run_turn = fixtures.v1.ConversationTests.run_turn

    def setUp(self):
        fixtures.v1.ConversationTests.setUp(self)
        self.send.request_id = "synthetic-request"
        self.path = Path(self.temp.name) / "private" / "speech_lane_failures.jsonl"
        self.console = []
        sink = logger.add(lambda message: self.console.append(str(message)), level="INFO", format="{message}")
        self.addCleanup(logger.remove, sink)
        self.write_finished = Event()
        write_failures = speech_failure_log._write_failures

        def write(*args):
            try:
                write_failures(*args)
            finally:
                self.write_finished.set()

        for item in (
            patch.object(speech_failure_log, "_LOG_PATH", self.path),
            patch.object(speech_failure_log, "_write_failures", side_effect=write),
            patch("open_llm_vtuber.conversations.single_conversation.formation_policy_digest", return_value="fixture"),
        ):
            item.start()
            self.addCleanup(item.stop)

    async def readback(self):
        self.assertTrue(await asyncio.to_thread(self.write_finished.wait, 3))
        line, = self.path.read_text(encoding="utf-8").splitlines()
        record = json.loads(line)
        self.assertEqual(record["request_id"], self.send.request_id)
        self.assertEqual(record["turn_id"], self.stores.call_args.kwargs["turn_id"])
        self.assertEqual(record["turn_id"], self.memories.call_args.args[2])
        self.assertEqual(record["character"], "fixture")
        self.assertTrue(any(f"trace=private/{self.path.name}#{record['turn_id']}" in row for row in self.console))
        return record

    def check_private(self, context, *values):
        exposed = repr((self.send.events, self.stores.call_args_list,
                        self.memories.call_args_list, context.agent_engine._memory, self.console))
        for value in values:
            self.assertNotIn(value, exposed)
        self.assertEqual(self.stores.call_args.kwargs["content"], DISPLAY)
        self.assertEqual(self.memories.call_args.args[3]["assistant_text"], DISPLAY)

    async def test_missing_and_recovery_invalid_anchor_share_request_and_turn(self):
        value = fixtures.lane([
            fixtures.anchor("valid", "合成測試說明"),
            fixtures.anchor("extra", "畫面", kind="fixture-rejected-anchor-kind"),
        ])
        raw = "\r\n " + json.dumps(value, ensure_ascii=False) + "\r\n"
        context, llm, _ = self.context([[DISPLAY + "\n<<<KURO_SPEECH_V"], [raw[:20], raw[20:]]])
        self.assertEqual(await self.run_turn(context), DISPLAY)
        record = await self.readback()
        main, recovery = record["failures"]
        self.assertEqual((main["role"], main["state"], main["output"]),
                         ("primary", "missing", {"status": "absent", "text": None}))
        self.assertEqual(main["validation"], dict(stage="marker", field="footer", reason="marker_not_recognized",
                                                  marker_prefix_length=len("<<<KURO_SPEECH_V"), markdown_marker_ignored=False))
        self.assertEqual((recovery["role"], recovery["state"], recovery["attempt"]), ("recovery", "invalid_anchor", 1))
        self.assertEqual(recovery["validation"], dict(stage="anchor", field="kind", reason="unsupported_kind", anchor_index=1))
        self.assertEqual(recovery["output"], {"status": "present", "text": raw})
        self.assertEqual(record["recovery"], dict(state="missing", attempts=1, last_attempt_state="invalid_anchor", missing_units=0))
        self.assertEqual(len(llm.calls), 2)
        self.tts.async_generate_audio.assert_not_awaited()
        self.check_private(context, "fixture-rejected-anchor-kind", "KURO_SPEECH")

    async def test_duplicate_keys_preserved_and_successful_recovery_has_no_raw_record(self):
        raw = '\r\n{"emotion": "fixture-first-value", "emotion": "fixture-second-value"}\r\n'
        context, _, _ = self.context([[DISPLAY + SPEECH_LANE_V2_MARKER + raw],
                                      [json.dumps(VALID, ensure_ascii=False)]])
        self.assertEqual(await self.run_turn(context), DISPLAY)
        record = await self.readback()
        main, = record["failures"]
        self.assertEqual(main["state"], "malformed")
        self.assertEqual(main["marker"], "<<<KURO_SPEECH_V2>>>")
        self.assertEqual(main["validation"], dict(stage="json", field="emotion", reason="duplicate_field", field_index=1))
        self.assertEqual(main["output"], {"status": "present", "text": raw})
        self.assertEqual(record["recovery"]["state"], "ready")
        self.assertEqual(record["recovery"]["last_attempt_state"], "ready")
        self.tts.async_generate_audio.assert_awaited_once()
        self.assertEqual(self.tts.async_generate_audio.await_args.kwargs["text"], SPOKEN)
        self.check_private(context, "fixture-first-value", "fixture-second-value")

    async def test_malformed_recovery_redacts_credentials_in_place(self):
        raw = r'{"pass\u0077ord": "fixture-secret-one", "password": "fixture-secret-two", "other": '
        expected = raw.replace("fixture-secret-one", "[redacted]").replace("fixture-secret-two", "[redacted]")
        main_raw = '\n{"other": "fixture-malformed-main",'
        context, _, _ = self.context([[DISPLAY + SPEECH_LANE_V2_MARKER + main_raw], [raw]])
        self.assertEqual(await self.run_turn(context), DISPLAY)
        record = await self.readback()
        main, recovery = record["failures"]
        self.assertEqual(main["output"], {"status": "present", "text": main_raw})
        self.assertEqual(recovery["output"], {"status": "redacted", "text": expected})
        self.assertEqual(recovery["validation"]["stage"], "json")
        self.assertEqual(recovery["validation"]["reason"], "invalid_json")
        self.assertEqual(recovery["validation"]["column"], len(raw) + 1)
        self.assertNotIn("fixture-secret", self.path.read_text(encoding="utf-8"))
        self.check_private(context, "fixture-malformed-main", "fixture-secret-one", "fixture-secret-two")

    async def test_main_invalid_anchor_is_readable_and_recovery_display_echo_is_redacted(self):
        bad = fixtures.lane([fixtures.anchor("a", "合成測試說明", importance="fixture-invalid-importance")])
        raw = "\n" + json.dumps(bad, ensure_ascii=False)
        context, _, _ = self.context([[DISPLAY + SPEECH_LANE_V2_MARKER + raw], [DISPLAY]])
        self.assertEqual(await self.run_turn(context), DISPLAY)
        record = await self.readback()
        main, recovery = record["failures"]
        self.assertEqual((main["role"], main["state"]), ("primary", "invalid_anchor"))
        self.assertEqual(main["validation"],
                         dict(stage="anchor", field="importance", reason="unsupported_importance", anchor_index=0))
        self.assertEqual(main["output"], {"status": "present", "text": raw})
        self.assertEqual(recovery["output"], {"status": "redacted", "text": "[context echo redacted]"})
        self.assertEqual(record["recovery"]["state"], "invalid_anchor")
        self.tts.async_generate_audio.assert_not_awaited()
        self.check_private(context, "fixture-invalid-importance")

    async def test_main_invalid_anchor_and_write_failure_preserve_playback_and_text(self):
        # Leave the worker blocked until Conversation has completed, then fail a real filesystem operation.
        self.path.parent.write_text("fixture blocks directory creation", encoding="utf-8")
        release = Event()
        write = speech_failure_log._write_failures

        def blocked(*args):
            release.wait(10)
            write(*args)

        self.addCleanup(release.set)
        bad = fixtures.lane([fixtures.anchor("1invalid", "合成測試說明")])
        context, _, _ = self.context([[DISPLAY + fixtures.footer(bad)], [json.dumps(VALID)]])
        try:
            with patch.object(speech_failure_log, "_write_failures", side_effect=blocked) as worker:
                self.assertEqual(await asyncio.wait_for(self.run_turn(context), 5), DISPLAY)
                self.assertFalse(self.write_finished.is_set())
                failure, = worker.call_args.args[1]
                self.assertEqual(failure.details, dict(stage="anchor", field="id", reason="invalid_id", anchor_index=0))
                self.tts.async_generate_audio.assert_awaited_once()
        finally:
            release.set()
        self.assertTrue(await asyncio.to_thread(self.write_finished.wait, 3))
        self.assertTrue(any("speech_failure_log unavailable" in row for row in self.console))
        self.assertFalse(self.path.exists())
        self.check_private(context, "1invalid")

    async def test_normal_and_deliberate_silent_do_not_schedule_log_writes(self):
        with patch("open_llm_vtuber.conversations.single_conversation.log_speech_failures") as schedule:
            for value, repair, audio_count in ((VALID, [], 1), (fixtures.lane(), [["fixture-rejected-silent-repair:"]], 0)):
                self.tts.async_generate_audio.reset_mock()
                context, _, _ = self.context([[DISPLAY + fixtures.footer(value)], *repair])
                self.assertEqual(await self.run_turn(context), DISPLAY)
                self.assertEqual(self.tts.async_generate_audio.await_count, audio_count)
            schedule.assert_not_called()
        self.assertFalse(self.path.exists())

    async def test_detailed_plain_text_success_only_logs_primary_missing(self):
        context, _, _ = self.context([[DISPLAY], [SPOKEN]])
        self.assertEqual(await self.run_turn(context, "請朗讀全文"), DISPLAY)
        record = await self.readback()
        self.assertEqual([failure["role"] for failure in record["failures"]], ["primary"])
        self.assertEqual(record["recovery"], dict(state="ready", attempts=1, last_attempt_state="ready", missing_units=0))
        self.tts.async_generate_audio.assert_awaited_once()

    def test_parser_distinguishes_ignored_literal_marker_from_empty_footer(self):
        parser = SpeechLaneParser()
        display = "例\n```text" + SPEECH_LANE_V2_MARKER + "\n```"
        self.assertEqual(parser.feed(display) + parser.finish_display(), display)
        missing = parser.result(fixtures.v1.CHAT_SPEECH_DEFAULTS)
        self.assertTrue(missing.failure.details["markdown_marker_ignored"])
        self.assertIsNone(missing.failure.raw)
        parser = SpeechLaneParser()
        self.assertEqual(parser.feed(DISPLAY + SPEECH_LANE_V2_MARKER) + parser.finish_display(), DISPLAY)
        empty = parser.result(fixtures.v1.CHAT_SPEECH_DEFAULTS)
        self.assertEqual(empty.failure.raw, "")
        self.assertEqual(empty.failure.details["reason"], "empty_payload")
