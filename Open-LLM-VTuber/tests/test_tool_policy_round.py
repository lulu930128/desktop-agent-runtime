"""One disk sample per synchronous phase. No external tool or native dialog."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from open_llm_vtuber.mcpp import tool_executor as te
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.types import FormattedTool


class PolicyRound(unittest.IsolatedAsyncioTestCase):
    name = "fixture::read"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "policy.json"
        env = patch.dict(os.environ, KURO_TOOL_POLICY_PATH=str(self.path))
        env.start()
        self.addCleanup(env.stop)
        self.policy("read_only")
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
        info = FormattedTool(schema, "fixture", canonical_id=self.name, wire_name="read", read_only=True)
        self.manager = ToolManager([], [], {self.name: info})
        self.client = Mock(spec=te.MCPClient)
        self.client.call_tool = AsyncMock(side_effect=self.wire)
        self.executor = te.ToolExecutor(self.client, self.manager)
        self.sent = []
        self.args = {"n": 1}
        self.connected = lambda args: None

    def policy(self, mode):
        self.path.write_text(json.dumps({"tools": {self.name: {"mode": mode}}}), encoding="utf8")

    async def wire(self, *, tool_args, dispatch_guard, **kwargs):
        self.connected(tool_args)
        self.denied = dispatch_guard()
        if not self.denied:
            self.sent.append(tool_args.copy())
        return te.ToolResult(content_items=[dict(type="text", text="fixture")])

    async def execute(self, running=None):
        selection = ToolSelection(self.manager, "OpenAI")
        selection.names = [self.name]
        events = []
        call = dict(id="fixture", name=self.name, input=self.args)
        async for row in self.executor.execute_tools([call], "OpenAI", selection):
            if row.get("status") == "running" and running:
                running()
            events.append(row)
        return events[-2]

    async def test_cost(self):
        with patch.object(te.ToolPolicy, "load_default", wraps=te.ToolPolicy.load_default) as loads, \
                patch.object(te, "validate_arguments", wraps=te.validate_arguments) as checks:
            started = time.perf_counter()
            for _ in range(20):
                await self.execute()
            print("policy/read", loads.call_count, checks.call_count, len(self.sent), time.perf_counter()-started)
            self.assertEqual((loads.call_count, checks.call_count, len(self.sent)), (60, 60, 20))

    async def test_change_after_connection(self):
        self.connected = lambda args: self.policy("deny")
        await self.execute()
        self.assertTrue(self.denied)
        self.assertFalse(self.sent)

    async def test_change_while_running(self):
        await self.execute(lambda: self.policy("deny"))
        self.client.call_tool.assert_not_called()

    async def test_valid_argument_replaced(self):
        self.connected = lambda args: args.update(n=2)
        await self.execute()
        self.assertFalse(self.sent)

    async def test_reserve_after_last_check_only(self):
        journal = self.executor.operations = Mock()
        journal.reserve.return_value = ""
        attempt = object()
        self.connected = lambda args: self.policy("deny")
        await self.executor.run_single_tool(self.name, "guard", self.args, attempt=attempt)
        self.assertFalse(self.sent)
        journal.reserve.assert_not_called()
        self.policy("read_only")
        self.connected = lambda args: None
        await self.executor.run_single_tool(self.name, "guard", self.args, attempt=attempt)
        journal.reserve.assert_called_once()
        self.assertIs(journal.reserve.call_args.args[0], attempt)
        self.assertEqual(journal.reserve.call_args.args[2], te.ToolPolicy.load_default().digest)
        self.assertEqual(len(self.sent), 1)

    async def test_mutation_between_preflight_and_dispatch(self):
        row = await self.execute(lambda: self.args.update(n=2))
        self.assertEqual(row["reason_code"], "arguments_changed")
        self.client.call_tool.assert_not_called()

    async def test_review(self):
        for mode in ("cancelled", "policy", "arguments", "approved"):
            self.policy("confirm")
            reviews = self.executor.reviews = Mock(receipts={})
            reviews.identity.return_value = "actor"

            async def review(name, args, *other):
                if mode == "policy":
                    self.policy("read_only")
                if mode == "arguments":
                    args.update(n=3)
                return "id", "confirmation_cancelled" if mode == "cancelled" else "approved"

            reviews.request = review
            await self.execute()
            self.assertEqual(len(self.sent), int(mode == "approved"), mode)
