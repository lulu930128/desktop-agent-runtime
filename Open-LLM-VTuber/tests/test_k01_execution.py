"""Execution evidence must precede display, memory, history and independent speech."""

import json
import unittest
from unittest.mock import AsyncMock, patch

import test_persona_journey as journey
from test_no_tool_query_truth import FixtureLLM
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
from open_llm_vtuber.mcpp.execution_evidence import ExecutionEvidence


FALSE = "市場查詢被權限擋下，我已經查了。"


async def pieces(text):
    for char in text:
        yield char


class Claims(unittest.IsolatedAsyncioTestCase):
    async def render(self, text, request="", **receipt):
        evidence = ExecutionEvidence(request)
        if receipt:
            evidence.observe(dict(type="tool_call_status", **receipt))
        return "".join([s async for s in evidence.stream(pieces(text))])

    async def test_attribution_and_non_execution(self):
        for text in (
            "她說「" + FALSE + "」我不認同。",
            "上一次查詢被權限擋下，當時我已經查了。",
            "並不是服務拒絕了我的請求。",
            "不能說我已經查了。",
            "查詢被權限擋下嗎？",
            "如果查詢被權限擋下，可以改天再試。",
            "請保留 " + chr(96) + FALSE + chr(96) + " 的措辭。",
            chr(96) * 3 + "\n" + FALSE + "\n" + chr(96) * 3,
            "今天先休息吧。明天可以再查。",
            "我已經查了你提供的表格。",
            "如何查詢拒絕原因？",
            "你問的是「服務拒絕了我的請求」這句話。",
            "上次查詢被權限擋下。這次我沒有查。",
            "我不能宣稱服務拒絕了我的請求。",
            "他說上次服務拒絕了我的請求。",
            "沒有證據顯示這次查詢被權限擋下。",
            "上次有人說：" + FALSE,
        ):
            with self.subTest(text=text):
                self.assertEqual(await self.render(text), text)
        self.assertEqual(await self.render(FALSE, "翻譯這段原文"), FALSE)
        self.assertEqual(
            await self.render(FALSE, "上次的原話是什麼？請逐字重述"), FALSE
        )

    async def test_receipts_are_turn_local(self):
        for event in (
            dict(result_received=True, outcome="owner_denied"),
            dict(result_received=True, outcome="reply_received"),
            dict(may_have_executed=True, outcome="result_unknown"),
        ):
            self.assertEqual(await self.render(FALSE, **event), FALSE)
        local = await self.render(
            "查詢被權限擋下。服務拒絕了我的請求。我已經查了。",
            outcome="policy_denied",
            may_have_executed=False,
        )
        self.assertIn("權限擋下", local)
        self.assertNotIn("服務拒絕", local)
        self.assertNotIn("已經查了", local)
        for event in (
            dict(tool_name="kuro_discover", result_received=True),
            dict(reason_code="invalid_arguments", may_have_executed=False),
            {},
        ):
            text = await self.render(
                "期限是週五。郵件查詢被權限擋下，我已經查了，附件仍待整理。", **event
            )
            self.assertIn("期限是週五", text)
            self.assertIn("附件仍待整理", text)
            self.assertNotIn("權限", text)
            self.assertNotIn("已經查", text)
            self.assertIn("尚未", text)

    async def test_cross_language_and_history_in_one_answer(self):
        value = await self.render("上次查詢被權限擋下，但這次我已透過工具查詢了。")
        self.assertIn("上次查詢被權限擋下", value)
        self.assertNotIn("我已透過", value)
        self.assertNotIn("拒否", await self.render("検索は権限不足で拒否されました。"))
        self.assertNotIn("denied", await self.render("My request was denied."))
        self.assertEqual(
            await self.render("I never said my request was denied."),
            "I never said my request was denied.",
        )

    async def test_quoted_history_request_and_interleaved_metadata(self):
        prior = "查詢被權限擋下。"
        text = await self.render(prior + "這次我已經查了。", "請回顧上次發生什麼")
        self.assertTrue(text.startswith(prior))
        self.assertNotIn("已經查了", text)

        async def stream():
            yield dict(type="text_delta", text="查詢被權")
            yield dict(type="message_delta")
            yield dict(type="text_delta", text="限擋下。")
            yield dict(type="message_stop")

        events = [e async for e in ExecutionEvidence().stream(stream())]
        self.assertNotIn("權限擋下", "".join(e.get("text", "") for e in events))
        self.assertEqual(events[-1]["type"], "message_stop")

    async def test_first_sentence_streams_before_provider_finishes(self):
        resumed = []

        async def source():
            yield "先保留這句。"
            resumed.append(True)
            yield FALSE

        stream = ExecutionEvidence().stream(source())
        self.assertEqual(await anext(stream), "先保留這句。")
        self.assertFalse(resumed)
        self.assertNotIn("權限", "".join([s async for s in stream]))

    async def test_prompt_text_and_json_arguments_are_distinct(self):
        agent = BasicMemoryAgent.__new__(BasicMemoryAgent)
        agent._llm = FixtureLLM()
        agent._llm.chat_completion = lambda *a, **kw: pieces(FALSE)
        agent.prompt_mode_flag = True
        agent._mcp_prompt_string = ""
        agent._compose_tool_system_prompt = lambda *a: "fixture"
        saved = []
        agent._add_message = lambda text, role: saved.append(text)
        events = [e async for e in agent._openai_tool_interaction_loop([], [{}])]
        text = "".join(e for e in events if isinstance(e, str))
        self.assertIn("尚未查詢", text)
        self.assertNotIn("權限", text)
        self.assertEqual(saved, [text])
        raw = json.dumps(
            dict(tool="read", arguments=dict(text=FALSE)), ensure_ascii=False
        )
        actual = "".join(
            [s async for s in ExecutionEvidence().stream(pieces(raw), prompt_json=True)]
        )
        self.assertEqual(actual, raw)


class Conversation(unittest.IsolatedAsyncioTestCase):
    # Use the same two real contexts and isolated stores as the profile journey.
    asyncSetUp = journey.PersonaJourney.asyncSetUp
    start = journey.PersonaJourney.start
    select = journey.PersonaJourney.select
    create_model = journey.PersonaJourney.create_model

    async def test_display_history_and_independent_speech(self):
        await self.select("kuro")
        agent = self.active.agent_engine
        agent._memory.append(dict(role="assistant", content="上次的舊拒絕"))
        for repair in (False, True):
            calls = []

            async def answer(messages, system=None, tools=None):
                calls.append(messages)
                spoken = (
                    "今日は休もう。" if repair else "検索は権限不足で拒否されました。"
                )
                footer = dict(
                    contract=journey.SPEECH_LANE_CONTRACT,
                    locale="ja-JP",
                    policy="summary",
                    text=spoken,
                    emotion="neutral",
                )
                async for chunk in pieces(
                    "已知期限是週五。"
                    + FALSE
                    + "請保留附件。"
                    + journey.SPEECH_LANE_MARKER
                    + json.dumps(footer, ensure_ascii=False)
                ):
                    yield chunk

            agent._llm.chat_completion = answer
            self.socket.send_text.reset_mock()
            bad = dict(state="ready", text="検索は権限不足で拒否されました。")
            with patch(
                "open_llm_vtuber.conversations.speech_recovery.recover_speech_lane",
                AsyncMock(return_value=bad),
            ) as recover:
                answer_text = await journey.single.process_single_conversation(
                    self.active, self.socket.send_text, "active", "請查詢進度"
                )
            self.assertEqual(recover.await_count, int(repair))
            self.assertEqual(len(calls), 1)
            self.assertIn("週五", answer_text)
            self.assertIn("保留附件", answer_text)
            self.assertIn("尚未查詢", answer_text)
            rows = journey.history.get_history(
                "kuro_01", self.threads["kuro"], strict=True
            )
            self.assertEqual(rows[-1]["content"], answer_text)
            packets = [
                json.loads(c.args[0]) for c in self.socket.send_text.await_args_list
            ]
            for value in (answer_text, str(agent._memory), str(rows), str(packets)):
                self.assertNotIn("權限擋下", value)
                self.assertNotIn("已經查了", value)
                self.assertNotIn("拒否されました", value)
            self.active.tts_engine.async_generate_audio.assert_not_awaited()
