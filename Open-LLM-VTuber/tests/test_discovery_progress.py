"""Reproduce redundant discovery without sending a model or domain request."""
import json
import unittest

from test_omi_effective_arguments import IDENTITY, setup
from test_k01_host import BatchInput, Claude, FixtureLLM, TextData, TextSource, chat_agent
from open_llm_vtuber.mcpp.tool_manager import DISCOVERY, ToolSelection
from open_llm_vtuber.mcpp.types import ToolCallFunctionObject, ToolCallObject


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_capability_rephrased_routes_to_real_alias(self):
        for mode in ("OpenAI", "Claude"):
            with self.subTest(mode=mode):
                policy, manager, executor, client, function, _ = setup()
                selection = ToolSelection(manager, mode)
                alias = function["name"]
                self.assertEqual(len(selection.descriptors()), 1)
                for i, request in enumerate((
                    {"service": "omi-search", "load": [IDENTITY]},
                    {"query": "omi_ask", "load": [IDENTITY]},
                )):
                    items = [e async for e in executor.execute_tools(
                        [{"name": DISCOVERY, "id": str(i), "input": request}], mode, selection)]
                    model = json.loads(items[-1]["results"][0]["content"])
                    self.assertEqual(model["call_as"], {IDENTITY: alias})
                    self.assertEqual(bool(model.get("no_new_capabilities")), bool(i))
                    tools = selection.descriptors()
                    self.assertIn(alias, selection.step_prompt())
                self.assertEqual(len(tools), 1)
                self.assertEqual((tools[0] if mode == "Claude" else tools[0]["function"])["name"], alias)
                self.assertFalse(selection.progress.accepts({"refresh": True}))
                client.call_tool.assert_not_awaited()

    async def test_noncompliant_provider_cannot_loop(self):
        for mode in ("OpenAI", "Claude", "prompt"):
            with self.subTest(mode=mode):
                _, manager, executor, client, *_ = setup()
                llm = Claude.__new__(Claude) if mode == "Claude" else FixtureLLM()
                agent = chat_agent(llm, manager, executor)
                agent._mcp_prompt_string = "Use JSON"
                calls = []

                async def respond(messages, system, tools=None):
                    calls.append(tools)
                    self.assertLessEqual(len(calls), 3)
                    args = {"load": [IDENTITY]}
                    if mode == "Claude":
                        yield dict(type="tool_use_complete", data=dict(name=DISCOVERY, id=str(len(calls)), input=args))
                        yield dict(type="message_stop")
                    elif mode == "prompt":
                        agent.prompt_mode_flag = True
                        yield json.dumps({"tool": DISCOVERY, "arguments": args})
                    else:
                        yield [ToolCallObject(id=str(len(calls)),
                                              function=ToolCallFunctionObject(DISCOVERY, json.dumps(args)))]

                llm.chat_completion = respond
                events = [e async for e in agent.chat(BatchInput([TextData(TextSource.INPUT, "查詢美股")]))]
                stages = [e for e in events if isinstance(e, dict) and e.get("stage") == "discovery"]
                self.assertEqual(len(calls), 3)
                self.assertEqual(stages[-1]["reason_code"], "discovery_stalled")
                self.assertFalse(any(e["may_have_executed"] for e in stages))
                client.call_tool.assert_not_awaited()

    async def test_search_then_load_and_new_operation(self):
        policy, manager, _, _, function, _ = setup()
        selection = ToolSelection(manager, "OpenAI")
        for query in ("omi_ask", "ask"):
            selection.descriptors()
            selection.model_discovery(await selection.discover({"query": query}, policy))
        tools = selection.descriptors()
        schema = tools[0]["function"]["parameters"]
        self.assertEqual(schema["required"], ["load"])
        self.assertIn(IDENTITY, schema["properties"]["load"]["items"]["enum"])
        self.assertTrue(selection.progress.accepts({"load": [IDENTITY]}))
        self.assertFalse(selection.progress.accepts({"load": ["different::omi_ask"]}))
        selection.model_discovery(await selection.discover({"load": [IDENTITY]}, policy))
        self.assertEqual(selection.descriptors()[-1]["function"]["name"], function["name"])
        selection.progress.operation()
        self.assertTrue(selection.progress.accepts({"query": "different"}))

    async def test_changed_schema_and_distinct_capabilities_continue(self):
        current = ToolSelection(setup()[1], "OpenAI")
        # A changing timestamp alone cannot keep the loop alive.
        for index in range(90):
            result = {"services": {"source": {"observed_at": index}},
                      "matches": [{"name": "source::tool_" + str(index)}]}
            self.assertNotIn("no_new_capabilities", current.model_discovery(result))
        update = {"services": {"source": {"observed_at": 99}}, "matches": result["matches"]}
        self.assertTrue(current.model_discovery(update)["no_new_capabilities"])
        update["services"]["source"]["schema_digest"] = "new"
        self.assertNotIn("no_new_capabilities", current.model_discovery(update))
