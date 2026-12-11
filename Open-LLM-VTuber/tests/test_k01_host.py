"""Synthetic source records through the production chat, selection and executor."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_no_tool_query_truth import FixtureLLM
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
from open_llm_vtuber.agent.output_types import SentenceOutput
from open_llm_vtuber.agent.stateless_llm.claude_llm import AsyncLLM as Claude
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import DISCOVERY, ToolManager
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.tool_result import ToolResult
from open_llm_vtuber.mcpp.types import FormattedTool, ToolCallObject, ToolCallFunctionObject


def chat_agent(llm, manager, executor):
    return BasicMemoryAgent(
        llm, "fixture", SimpleNamespace(extract_emotion=lambda _: []),
        use_mcpp=True, tool_manager=manager, tool_executor=executor,
        tts_preprocessor_config=SimpleNamespace(
            remove_special_char=False, ignore_brackets=True, ignore_parentheses=True,
            ignore_asterisks=True, ignore_angle_brackets=True),
        segment_method="regex",
    )


class Delivery(unittest.IsolatedAsyncioTestCase):
    async def test_source_answers_survive(self):
        for mode in ("native", "Claude", "prompt"):
            for question, wire, marker in (
                ("列出我的自選股", "omi_read_fixed_research_roster", "ROSTER"),
                ("讀取程式提名", "omi_list_research_proposals", "NOMINATION"),
                ("查一下台股程式提名", "omi_list_research_proposals", "NOMINATION"),
                ("列出台股盤後自動清單", "omi_list_research_proposals", "SCREEN"),
                ("台股清單", "omi_list_research_proposals", "ZERO"),
                ("台股詳情", "omi_read_research_proposal", "FUTURE"),
                ("台股行情", "omi_ask", "STALE"),
            ):
                with self.subTest(mode=mode, question=question):
                    name = "omi-search::" + wire
                    info = FormattedTool({"type":"object"}, "omi-search", canonical_id=name,
                                         wire_name=wire, read_only=True)
                    adapter = object.__new__(ToolAdapter)
                    adapter.schema_profile = "openai_non_strict"
                    mapping = {name:info}
                    manager = ToolManager(*adapter.format_tools_for_api(mapping), mapping)
                    client = AsyncMock()
                    client.call_tool.return_value = ToolResult(structured_content={
                        "schema":"omi.decision.v4" if marker == "STALE" else "future.73",
                        "items":[] if marker == "ZERO" else [1], "limitations":marker})
                    executor = ToolExecutor(client, manager)
                    executor._tool_policy = ToolPolicy({"tools":{}, "owner_services":["omi-search"]})
                    llm = Claude.__new__(Claude) if mode == "Claude" else FixtureLLM()
                    agent = chat_agent(llm, manager, executor)
                    agent._mcp_prompt_string = "Use JSON"
                    calls = []

                    async def respond(messages, system, tools=None):
                        if mode == "prompt" and calls:
                            agent.prompt_mode_flag = True
                        calls.append(str(messages[-1]))
                        if len(calls) <= 2:
                            tool, args = (DISCOVERY, {"load":[name]}) if len(calls)==1 else (info.api_name,{})
                            if mode == "Claude":
                                yield dict(type="tool_use_complete",data=dict(name=tool,id=str(len(calls)),input=args))
                                yield dict(type="message_stop")
                            elif mode == "prompt" and len(calls)==2:
                                yield json.dumps(dict(tool=tool,arguments={} if marker=="ROSTER" else "{}",mcp_server="omi-search"))
                            else:
                                yield [ToolCallObject(id="1",function=ToolCallFunctionObject(tool,json.dumps(args)))]
                            return
                        self.assertIn(marker, calls[-1])
                        if mode == "Claude":
                            yield dict(type="text_delta",text=marker+"。")
                            yield dict(type="message_stop")
                        else:
                            yield marker+"。"

                    llm.chat_completion = respond
                    events = [e async for e in agent.chat(BatchInput([TextData(TextSource.INPUT, question)]))]
                    display = "".join(e.display_text.text for e in events if isinstance(e,SentenceOutput))
                    client.call_tool.assert_awaited_once()
                    self.assertEqual(client.call_tool.await_args.kwargs["tool_name"],wire)
                    self.assertIn(marker,display)
                    self.assertIn(marker,agent._memory[-1]["content"])

    async def test_resume_after_no_tools_and_keep_pages_separate_from_failure(self):
        import hashlib

        keys = ["orchard::page", "harbor::page"]
        mapping = {key: FormattedTool({"type": "object"}, key.split("::")[0],
                                     canonical_id=key, wire_name="page", read_only=True)
                   for key in keys}
        adapter = object.__new__(ToolAdapter)
        adapter.schema_profile = "openai_non_strict"
        manager = ToolManager(*adapter.format_tools_for_api(mapping), mapping)
        client = AsyncMock()
        pages = [
            dict(items=list(range(100)), next_cursor="page-two", observed_at="yesterday"),
            dict(items=list(range(100,180)), next_cursor="still-more", warnings=["TAIL_WARNING"]),
        ]

        async def serve(**kw):
            if kw["server_name"] == "harbor":
                return ToolResult(status="failed", is_error=True, reason_code="source_error",
                                  structured_content={"error":"NO_HARBOR_DATA"})
            index = int(kw["tool_args"].get("cursor") == "page-two")
            return ToolResult(structured_content=pages[index])

        client.call_tool.side_effect = serve
        executor = ToolExecutor(client, manager)
        executor._tool_policy = ToolPolicy({"tools":{}, "owner_services":["orchard","harbor"]})
        llm = FixtureLLM()
        agent = chat_agent(llm, manager, executor)
        received = []

        def call(identifier, key, args):
            name = DISCOVERY if key == DISCOVERY else mapping[key].api_name
            return ToolCallObject(id=identifier, function=ToolCallFunctionObject(name, json.dumps(args)))

        async def respond(messages, system, tools=None):
            received.append((list(messages), bool(tools)))
            step = len(received)
            if step == 1:
                yield "本輪未查詢。"
            elif step == 2:
                yield [call("select", DISCOVERY, {"load":keys})]
            elif step == 3:
                yield [call("first",keys[0],{}), call("other",keys[1],{})]
            elif step == 4:
                yield [call("second",keys[0],{"cursor":"page-two"})]
            else:
                yield "orchard 只取兩頁，仍有後續。harbor 查詢失敗。"

        llm.chat_completion = respond

        async def ask(text):
            events = [e async for e in agent.chat(BatchInput([TextData(TextSource.INPUT,text)]))]
            return "".join(e.display_text.text for e in events if isinstance(e,SentenceOutput))

        await ask("不要用任何工具")
        self.assertFalse(received[0][1])
        client.call_tool.assert_not_awaited()
        display = await ask("請讀兩個服務，第一個只取兩頁")
        self.assertTrue(received[1][1])
        self.assertEqual(client.call_tool.await_count,3)
        messages = received[-1][0]
        payload = {x["tool_call_id"]:x["content"] for x in messages if x.get("role")=="tool"}
        self.assertIn("NO_HARBOR_DATA",payload["other"])
        self.assertIn("仍有後續",display)
        self.assertIn("harbor 查詢失敗",display)
        for key, expected in zip(("first","second"),pages):
            actual = json.loads(payload[key])
            fingerprint = lambda obj: hashlib.sha256(json.dumps(obj,sort_keys=True).encode()).digest()
            self.assertEqual(fingerprint(actual),fingerprint(expected))
