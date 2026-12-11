import unittest
from unittest.mock import AsyncMock
from mcp.types import CallToolResult
from test_mcp_m0_discovery import fixture, page
from test_omi_effective_arguments import setup, IDENTITY
from open_llm_vtuber.mcpp.tool_manager import ToolSelection
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor


class SelectionLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_mixed(self):
        policy, manager, *_ = setup()
        selection = ToolSelection(manager, "OpenAI")
        result = await selection.discover({"load": [IDENTITY, "wrong"]}, policy)
        self.assertEqual(result["loaded"], [IDENTITY])
        self.assertEqual(result["unavailable"], ["wrong"])
        await selection.discover({"load": []}, policy)
        self.assertEqual(selection.names, [])

    async def test_refresh_between_advertisement_and_dispatch(self):
        from copy import deepcopy

        policy, manager, executor, client, *_ = setup()
        selection = ToolSelection(manager, "OpenAI")
        await selection.discover({"load": [IDENTITY]}, policy)
        selection.descriptors()
        replacement = deepcopy(manager.tools[IDENTITY])
        replacement.input_schema["description"] = "Changed by owner"
        manager.tools[IDENTITY] = replacement
        events = [
            x
            async for x in executor.execute_tools(
                [dict(id="old", name=IDENTITY, input={"question": "public"})], "OpenAI", selection
            )
        ]
        self.assertEqual(events[-2]["reason_code"], "schema_changed")
        client.call_tool.assert_not_awaited()

    async def test_session_cache_and_change(self):
        client, session = fixture([page("a"), page("b")])
        client.active_sessions["fake"] = session
        session.call_tool = AsyncMock(return_value=CallToolResult(content=[]))
        for _ in range(2):
            self.assertFalse((await client.call_tool("fake", "a", {})).is_error)
        self.assertEqual(session.list_tools.await_count, 1)
        client.invalidate("fake")
        self.assertEqual((await client.call_tool("fake", "a", {})).reason_code, "tool_unavailable")
        self.assertEqual(session.call_tool.await_count, 2)

    async def test_concurrent_cold(self):
        import asyncio

        client, session = fixture([])
        client.active_sessions["fake"] = session

        async def delayed(**kwargs):
            await asyncio.sleep(0)
            return page("a")

        session.list_tools.side_effect = delayed
        session.call_tool = AsyncMock(return_value=CallToolResult(content=[]))
        results = await asyncio.gather(*(client.call_tool("fake", "a", {}) for _ in range(2)))
        self.assertTrue(all(not r.is_error for r in results))
        self.assertEqual(session.list_tools.await_count, 1)
        self.assertEqual(session.call_tool.await_count, 2)

    async def test_explicit(self):
        for power, name, args in [
            ("normal", "search_web", dict(max_results=9)),
            ("deep", "search_web", dict(max_results=2)),
            ("normal", "fetch_content", dict(max_chars=10000)),
            ("fast", "advanced_search_web", dict(max_results=6, fetch_top_pages=2, depth="deep")),
        ]:
            from open_llm_vtuber.mcpp.types import FormattedTool
            from open_llm_vtuber.mcpp.tool_manager import ToolManager
            from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
            from open_llm_vtuber.mcpp.tool_result import ToolResult
            key = "kuro-web::"+name
            client = AsyncMock()
            client.call_tool.return_value = ToolResult()
            manager = ToolManager(initial_tools_dict={key:FormattedTool({"type":"object"},"kuro-web",wire_name=name)})
            executor = ToolExecutor(client, manager, power)
            executor._tool_policy = ToolPolicy({"tools":{key:{"mode":"read_only"}}})
            for supplied in (args,{},{"flag":False,"count":0,"items":[]}):
                events = [row async for row in executor.execute_tools([dict(id="x",name=key,input=supplied)],"OpenAI")]
                self.assertEqual(events[-2]["status"],"completed")
                self.assertEqual(client.call_tool.await_args.kwargs["tool_args"],supplied)
