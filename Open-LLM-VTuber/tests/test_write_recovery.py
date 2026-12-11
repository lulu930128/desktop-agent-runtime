"""Workspace durable readback through separate model turns on one executor."""

import unittest
from unittest.mock import AsyncMock

from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.types import FormattedTool
from test_owner_receipts import result

WRITE = "project-workspace::create_text_file"
READ = "project-workspace::get_write_operation"


class Recovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tools = {
            n: FormattedTool(
                {"type": "object"},
                "project-workspace",
                canonical_id=n,
                wire_name=n.split("::")[1],
                read_only=n == READ,
            )
            for n in (WRITE, READ)
        }
        self.manager = ToolManager([], [], tools)
        self.client = AsyncMock()
        self.executor = ToolExecutor(self.client, self.manager)
        self.executor._tool_policy = ToolPolicy({"owner_services": ["project-workspace"], "tools": {}})
        self.args = dict(root="projects", path="fixture", content="safe", operation_id="original")

    async def run_call(self, name, args, data, selection=None):
        self.client.call_tool.return_value = result(data, tool=name.split("::")[1])
        turn = selection or ToolSelection(self.manager, "OpenAI")
        turn.names = [WRITE, READ]
        rows = [
            x
            async for x in self.executor.execute_tools(
                [dict(id="call", name=name, input=args)], "OpenAI", turn
            )
        ]
        return rows[-2]

    async def lose_reply(self):
        r = await self.run_call(
            WRITE,
            self.args,
            dict(
                ok=False,
                applied="unknown",
                operation_id=self.args["operation_id"].lower(),
                code="OPERATION_OUTCOME_UNKNOWN",
            ),
        )
        self.assertEqual(r["outcome"], "result_unknown")

    async def read(self, data, turn=None):
        return await self.run_call(
            READ, {"operation_id": "original"}, {"operation_id": "original", **data}, turn
        )

    async def test_unknown_stays_blocked(self):
        await self.lose_reply()
        for data in [
            dict(ok=False, code="OPERATION_NOT_FOUND"),
            dict(ok=False, applied=False, replayed=True, operation_id="other"),
            dict(ok=False, applied=False, replayed=True, retrySafe=False),
            dict(ok=True, replayed=True, root="projects", path="elsewhere", changed=True),
            dict(ok=False, applied=False, auditComplete=False),
        ]:
            await self.read(data)
            row = await self.run_call(WRITE, dict(self.args, operation_id="fresh"), {})
            self.assertEqual(row["outcome"], "result_unknown")
            self.assertIn("original", row["content"])
        self.assertEqual(self.client.call_tool.await_count, 6)

    async def test_definitive_rejection_allows_new_checked_request(self):
        await self.lose_reply()
        await self.read(dict(ok=False, replayed=True, applied=False, code="WRITE_FAILED"))
        self.assertEqual(self.client.call_tool.await_count, 2)
        row = await self.run_call(WRITE, dict(self.args, operation_id="fresh"), dict(ok=True))
        self.assertEqual(row["outcome"], "reply_received")
        self.assertEqual(self.client.call_tool.await_count, 3)

    async def test_windows_owner_normalization_is_narrow(self):
        oid = "DA9E4600-CC51-447F-B6CC-72BAC303734C"
        self.args.update(operation_id=oid, path=r"Dir\Name.txt")
        await self.lose_reply()
        retry = dict(self.args, path="Dir/Name.txt", operation_id=oid.lower())
        receipt = dict(
            operation_id=oid.lower(),
            replayed=True,
            ok=True,
            changed=True,
            root="projects",
            path="dir/Name.txt",
        )
        await self.run_call(READ, {"operation_id": oid}, receipt)
        self.assertEqual((await self.run_call(WRITE, retry, {}))["outcome"], "result_unknown")
        await self.run_call(READ, {"operation_id": oid}, dict(receipt, path=retry["path"]))
        self.assertEqual((await self.run_call(WRITE, retry, {}))["outcome"], "receipt_replayed")
        self.assertEqual(self.client.call_tool.await_count, 3)

    async def test_completed_uses_receipt_without_writing(self):
        await self.lose_reply()
        turn = ToolSelection(self.manager, "OpenAI")
        await self.read(dict(ok=True, replayed=True, changed=True, root="projects", path="fixture"), turn)
        for args, selection in [(dict(self.args, operation_id="fresh"), turn), (self.args, None)]:
            row = await self.run_call(WRITE, args, {}, selection)
            self.assertEqual(row["outcome"], "receipt_replayed")
            self.assertFalse(row["may_have_executed"])
            self.assertIn("original", row["content"])
        self.assertEqual(self.client.call_tool.await_count, 2)
