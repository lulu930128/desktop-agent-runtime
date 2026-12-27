import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from test_k01_host import chat_agent, FixtureLLM, BatchInput, TextData, TextSource, ToolManager
from test_write_recovery import WRITE, READ
from open_llm_vtuber import chat_event_manager as history
from open_llm_vtuber.chat_history_manager import store_message
from open_llm_vtuber.conversations.single_conversation import _record_speech_status, _store_tool_status_event
from open_llm_vtuber.mcpp.tool_result import ToolResult, normalize_result, failure_notice
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.tool_manager import ToolSelection
from open_llm_vtuber.mcpp.types import FormattedTool


class Receipts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir,Path.cwd())
        os.chdir(tmp.name)
        env = patch.dict(os.environ,KURO_MEMORY_ROOT=str(Path(tmp.name)/"memory"))
        env.start()
        self.addCleanup(env.stop)
        self.ctx=NS(history_uid="thread",character_config=NS(conf_uid="fixture"))
        store_message("fixture", "thread", "human", "synthetic question")
        self.client=AsyncMock()
        self.manager=ToolManager(initial_tools_dict={
            n:FormattedTool({"type":"object"},"project-workspace",canonical_id=n,
                            wire_name=n.split("::")[1],read_only=n==READ) for n in (WRITE,READ)})
        self.executor=ToolExecutor(self.client,self.manager)
        self.executor._tool_policy=ToolPolicy(dict(tools={},owner_services=["project-workspace"]))
        self.turn=ToolSelection(self.manager,"OpenAI")
        self.turn.names=[WRITE,READ]
        self.states={}
        self.events=[]

    async def call(self,name,args):
        calls=[dict(id=str(len(self.events)),name=name,input=args)]
        async for row in self.executor.execute_tools(calls,"OpenAI",self.turn):
            if row["type"]=="tool_call_status":
                self.events.append(row)
                _record_speech_status(self.states,row)
                await _store_tool_status_event(actor="fixture",history="thread",notify=None,output_item=row,skip_history=False,
                                         turn_id="original",project_id="project")

    async def test_cancel_before_confirmation(self):
        self.executor._tool_policy=ToolPolicy(dict(tools={WRITE:dict(mode="confirm")}))
        self.executor.reviews=Mock()
        self.executor.reviews.request=AsyncMock(side_effect=asyncio.CancelledError)
        with self.assertRaises(asyncio.CancelledError):
            await self.call(WRITE,dict(operation_id="pending"))
        self.client.call_tool.assert_not_awaited()
        self.assertFalse(self.executor._uncertain_writes)
        row=self.events[-1]
        self.assertFalse(row["may_have_executed"])
        self.assertIn("未送出",failure_notice(row))
        self.assertEqual(row["operation_id"],"pending")

    async def test_two_applied_lost_replies_only_one_settles(self):
        applied=[]
        async def lose(**kwargs):
            applied.append(kwargs["tool_args"]["operation_id"])
            raise asyncio.CancelledError
        self.client.call_tool.side_effect=lose
        for oid in ("left","right"):
            args=dict(root="projects",path=oid,operation_id=oid,content="sample")
            with self.assertRaises(asyncio.CancelledError):
                await self.call(WRITE,args)
            row=self.events[-1]
            self.assertEqual(row["outcome"],"result_unknown")
            self.assertEqual(row["execution_status"],"unknown")
            self.assertTrue(row["may_have_executed"])
            self.assertFalse(row["result_received"])
            self.assertEqual(row["operation_id"],oid)
            await self.call(WRITE,dict(args,operation_id="replacement"))
            self.assertEqual(self.events[-1]["operation_id"],oid)
        self.assertEqual(applied,["left","right"])
        self.client.call_tool.side_effect=None
        for payload in (dict(state="pending"),dict(code="OPERATION_NOT_FOUND"),
                        dict(ok=True,replayed=True,changed=True,root="projects",path="left")):
            self.client.call_tool.return_value=ToolResult(structured_content=dict(operation_id="left",**payload))
            await self.call(READ,dict(operation_id="left"))
        self.assertEqual(len(self.executor._uncertain_writes),1)
        self.assertEqual(list(self.states.values()).count((WRITE,"unknown")),1)
        rows=history.read_history_events("fixture","thread")
        self.assertEqual(rows[0]["detail"]["receipt_key"],rows[-1]["detail"]["settled"][0])
        self.assertEqual(rows[0]["detail"]["operation_id"],"left")
        self.assertNotIn("被限制層擋下",str(rows))

    async def test_long_result_tail_history_and_scope(self):
        obj={"items":[dict(status="row",text="x"*1024) for _ in range(200)]}
        obj["items"][-1].update(warnings=["TAIL_WARNING"],next_cursor="next",password="NEVER_SEND")
        result=ToolResult(structured_content=obj)
        text=result.model_text()
        self.assertIn("TAIL_WARNING",text)
        self.assertIn("truncated",text)
        self.assertNotIn("NEVER_SEND",text)
        self.assertEqual(result.claude_content()[0]["text"],text)
        self.client.call_tool.return_value=result
        await self.call(READ,{})
        rows=history.read_history_events("fixture","thread")
        self.assertEqual(len(rows),1)
        self.assertIn("TAIL_WARNING",str(rows))
        self.assertNotIn("NEVER_SEND",str(rows))
        self.assertFalse(history.read_history_events("other","thread"))
        history.store_history_event(conf_uid="fixture",history_uid="thread",event_type="omi_evidence",
            detail=dict(kind="omi_evidence",human_answer="LEGACY_ONLY"),compact_detail=False)
        for project,expected,absent in [("project","TAIL_WARNING","LEGACY_ONLY"),("","LEGACY_ONLY","TAIL_WARNING")]:
            llm=FixtureLLM()
            agent=chat_agent(llm,self.manager,self.executor)
            agent.set_memory_from_history("fixture","thread")
            batch=BatchInput([TextData(TextSource.INPUT,"不用工具")],metadata={"memory_project_id":project})
            _=[item async for item in agent.chat(batch)]
            messages=str(llm.calls[0][0])
            self.assertIn(expected,messages)
            self.assertIn("not a current result",messages)
            self.assertNotIn(absent,messages)
            self.assertNotIn("_historical_receipt",messages)

    def test_unfamiliar_fields_are_data_and_resources_are_not_claimed_read(self):
        raw=Mock()
        raw.model_dump.return_value=dict(structuredContent=dict(ok=False,status="pending",code="UNKNOWN_MEANING"),
            content=[dict(type="resource_link",uri="file:///fixture"),dict(type="resource",
                     resource=dict(uri="test://binary",blob="QUJD"))],_meta={"private":"NEVER_SEND"})
        result=normalize_result(raw,server_id="unfamiliar")
        self.assertFalse(result.is_error)
        self.assertEqual(result.content_items[1]["resource"]["blob"],"QUJD")
        for text in (result.model_text(),str(result.claude_content())):
            self.assertIn("pending",text)
            self.assertIn("not been read",text)
            self.assertNotIn("QUJD",text)
            self.assertNotIn("NEVER_SEND",text)
