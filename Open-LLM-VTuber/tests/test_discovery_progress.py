"""Reproduce redundant discovery without sending a model or domain request."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from mcp.types import Tool, ToolAnnotations

from test_omi_effective_arguments import IDENTITY, setup
from test_k01_host import BatchInput, Claude, FixtureLLM, TextData, TextSource, chat_agent
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import DISCOVERY, ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.tool_result import ToolResult
from open_llm_vtuber.mcpp.turn_scope import TurnScope
from open_llm_vtuber.mcpp.types import DiscoveryResult, FormattedTool, ToolCallFunctionObject, ToolCallObject


def directory_fixture():
    definitions = {
        "kuro-mail": ["search_inbox", "read_message", "send_message", "save_draft"],
        "reference": ["read_message", *[f"entry_{i:02d}" for i in range(15)]],
    }
    policy = ToolPolicy({"owner_services": list(definitions), "tools": {
        "kuro-mail::search_inbox": {"mode": "read_only"},
        "kuro-mail::read_message": {"mode": "read_only"},
        "kuro-mail::send_message": {"mode": "deny"},
        "kuro-mail::save_draft": {"mode": "confirm"},
    }})
    adapter = ToolAdapter(SimpleNamespace())
    tools = {}
    peers = {}
    for service, wires in definitions.items():
        specs = [Tool(name=wire, description=wire, inputSchema={"type": "object"},
                      annotations=ToolAnnotations(readOnlyHint=wire not in ("send_message", "save_draft")))
                 for wire in wires]
        peers[service] = DiscoveryResult(service, specs, complete=True)
        for spec in specs:
            name = f"{service}::{spec.name}"
            tools[name] = FormattedTool(spec.inputSchema, service, canonical_id=name, wire_name=spec.name)
    peers["offline"] = DiscoveryResult("offline", reason="transport_offline", retry_after=float("inf"))
    peers["auth"] = DiscoveryResult("auth", reason="source_auth_denied")
    o, c = adapter.format_tools_for_api(tools)
    manager = ToolManager(o, c, tools)
    adapter.discovery_results = peers
    manager.bind_discovery(adapter, peers)
    client = AsyncMock()
    client.call_tool.return_value = ToolResult(structured_content={"ok": True})
    executor = ToolExecutor(client, manager)
    executor._tool_policy = policy
    return policy, manager, executor, client


class DiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_service_id_recovers_from_repeated_miss_then_searches_and_reads(self):
        for mode in ("OpenAI", "Claude"):
            with self.subTest(mode=mode):
                _, manager, executor, client = directory_fixture()
                selection = ToolSelection(manager, mode)

                async def run(name, args):
                    selection.descriptors()
                    return [e async for e in executor.execute_tools(
                        [{"name": name, "id": "fixture", "input": args}], mode, selection)]

                async def discover(**args):
                    events = await run(DISCOVERY, args)
                    content = events[-1]["results"][0]["content"]
                    if isinstance(content, list):
                        content = content[0]["text"]
                    return json.loads(content)

                await discover(query="unmatched text", load=["mail"])
                await discover(query="search_inbox")
                repair = await discover(load=["kuro-mail"])
                self.assertEqual(repair["service_loads"]["kuro-mail"], "select_tool")
                self.assertNotIn("no_new_capabilities", repair)
                self.assertEqual(repair["loaded"], [])
                self.assertEqual({row["name"] for row in repair["matches"]}, {
                    "kuro-mail::search_inbox", "kuro-mail::read_message", "kuro-mail::save_draft"})
                client.call_tool.assert_not_awaited()
                names = ["kuro-mail::search_inbox", "kuro-mail::read_message"]
                loaded = await discover(load=names)
                for canonical in names:
                    events = await run(loaded["call_as"][canonical], {})
                    self.assertTrue(any(e.get("execution_status") == "succeeded" for e in events))
                self.assertEqual([c.kwargs["tool_name"] for c in client.call_tool.await_args_list],
                                 ["search_inbox", "read_message"])

    async def test_service_choices_preserve_scope_policy_and_existing_selection(self):
        policy, manager, executor, client = directory_fixture()
        selection = ToolSelection(manager, "OpenAI")
        preloaded = "reference::read_message"
        await selection.discover({"load": [preloaded]}, policy)
        repair = await selection.discover({"detail": "full", "load": ["kuro-mail", "offline", "auth", "typo"]}, policy)
        self.assertEqual(repair["loaded"], [preloaded])
        self.assertEqual(repair["service_loads"], {
            "kuro-mail": "select_tool", "offline": "transport_offline", "auth": "source_auth_denied"})
        self.assertEqual(repair["unavailable"], ["typo"])
        self.assertEqual(repair["details"], [{"name": "typo", "reason_code": "unknown_tool"}])
        self.assertEqual({r["name"]: r.get("reason_code") for r in repair["matches"] if r["name"].startswith("kuro-mail::")}, {
            "kuro-mail::save_draft": "confirmation_required", "kuro-mail::read_message": None,
            "kuro-mail::search_inbox": None})

        mixed = await selection.discover({"detail": "tools", "mode": "append", "load": [
            "reference", "kuro-mail::save_draft", "kuro-mail::send_message"]}, policy)
        self.assertEqual(mixed["loaded"], [preloaded, "kuro-mail::save_draft"])
        self.assertEqual(mixed["details"][0]["reason_code"], "policy_disabled")
        self.assertEqual(executor.check_call("kuro-mail::save_draft", {}).reason_code, "confirmation_required")
        restricted = ToolSelection(manager, "OpenAI", TurnScope(project_tools=("kuro-mail::read_message",)))
        repair = await restricted.discover({"detail": "tools", "load": ["kuro-mail", "offline"]}, policy)
        self.assertEqual(repair["service_loads"]["offline"], "turn_source_restricted")
        self.assertEqual([r["name"] for r in repair["matches"]], ["kuro-mail::read_message"])
        denied = await restricted.discover({"detail": "tools", "load": ["kuro-mail"]}, ToolPolicy({}))
        self.assertEqual(denied["service_loads"]["kuro-mail"], "no_selectable_tools")
        self.assertFalse(denied.get("matches"))
        client.call_tool.assert_not_awaited()

    async def test_service_repair_after_load_only_offer_and_paginated_choices(self):
        policy, manager, _, _ = directory_fixture()
        selection = ToolSelection(manager, "OpenAI")
        browse = {"detail": "tools", "service": "reference"}
        for _ in range(2):
            selection.descriptors()
            selection.model_discovery(await selection.discover(browse, policy))
        schema = selection.descriptors()[0]["function"]["parameters"]
        self.assertEqual(schema["required"], ["load"])
        self.assertTrue(selection.progress.accepts({"load": ["reference"]}))
        self.assertFalse(selection.progress.accepts({"load": ["arbitrary"]}))
        request = {"detail": "tools", "load": ["reference"]}
        first = selection.model_discovery(await selection.discover(request, policy))
        self.assertNotIn("no_new_capabilities", first)
        self.assertEqual(first["next_offset"], 12)
        selection.descriptors()
        last = selection.model_discovery(await selection.discover({**request, "offset": 12}, policy))
        self.assertEqual(len(first["matches"]) + len(last["matches"]), 16)
        self.assertFalse(last["loaded"])
        selection.descriptors()
        repeated = selection.model_discovery(await selection.discover(request, policy))
        self.assertTrue(repeated["no_new_capabilities"])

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
