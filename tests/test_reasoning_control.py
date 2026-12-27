"""K10: disposable settings, request assembly, cancellation and turn isolation."""
import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from tempfile import TemporaryDirectory

from kuro_launcher.config import update_reasoning, read_reasoning
from kuro_launcher.qt_web_protocol import validate, Rejected
from open_llm_vtuber.agent.stateless_llm_factory import LLMFactory
from open_llm_vtuber.agent.stateless_llm.reasoning import ReasoningTurn, capability, role_turn
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM, ProviderFailure
from open_llm_vtuber.agent_workspace.store import WorkError
from test_agent_workspace import WorkFixture, change
from test_gpt6_responses_routing import FakeStream, evt


class ContractTests(TestCase):
    def test_model_endpoint_default_and_snapshot(self):
        query = LLMFactory.reasoning_capability
        self.assertEqual(query("openai_llm",model="gpt-6-astra").default,"low")
        luna = query("openai_llm",model="gpt-6-luna-2026-11-01")
        self.assertEqual((luna.default,luna.provider_default),("none","medium"))
        self.assertIn("max",luna.levels)
        self.assertEqual(query("openai_llm",model="gpt-6-future").status,"unknown")
        self.assertEqual(query("openai_llm",model="gpt-4o").status,"unsupported")
        self.assertEqual(query("claude_llm",model="gpt-6-luna").status,"unknown")
        self.assertEqual(query("openai_llm",model="gpt-6-luna",base_url="https://example.invalid/v1").status,"unknown")

    def test_discovery_mode_is_not_effort(self):
        def cap(values):
            return capability("ollama_llm","local","http://127.0.0.1:11434/v1",thinking=dict(values=values, default=True))
        self.assertEqual(cap([False]).status,"unsupported")
        self.assertEqual(cap([False,True]).levels,("off","on"))
        self.assertIs(ReasoningTurn("off").begin(cap([False,True]))["mapped"],False)
        self.assertEqual(cap([1]).status,"unknown")
        self.assertEqual(ReasoningTurn("high").begin(cap([False,True]))["status"],"rejected")
        self.assertEqual(ReasoningTurn("auto").begin(cap(["low","medium"]))["status"],"rejected")
        auto = replace(cap(["low","medium"]),auto_policy="qwen38-r4-v1")
        turn = ReasoningTurn("auto")
        self.assertEqual(turn.begin(auto,[dict(role="user",content="多步分析")])["mapped"],"medium")
        self.assertEqual(turn.begin(auto,[])["mapped"],"medium")
        self.assertEqual(ReasoningTurn("low").begin(auto,[dict(role="user",content="多步")])["mapped"],"low")

    def test_role_overrides_revision_and_reset(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"launcher.yaml"
            path.write_bytes(b"other: 42\r\n")
            rev=read_reasoning(path,"a","x")["revision"]
            updated=update_reasoning(path,"a","x","high",rev)
            with self.assertRaises(ValueError):
                update_reasoning(path,"b","x","low",rev)
            with patch.dict(os.environ,KURO_LAUNCHER_SETTINGS_FILE=str(path)):
                self.assertEqual(role_turn("a","x","low").requested,"low")
                self.assertEqual(role_turn("a","x").requested,"high")
                self.assertIsNone(role_turn("b","x").requested)
                self.assertIsNone(role_turn("a","y").requested)
            self.assertIsNone(update_reasoning(path,"a","x","",updated["revision"])["preference"])
            self.assertTrue(path.read_bytes().startswith(b"other: 42\r\n"))

    def test_mic_and_text_contract(self):
        self.assertTrue(validate("control",dict(action="mic-submit",payload={},reasoning_effort="high")))
        self.assertTrue(validate("sendText",dict(text="q",attachments=[],reasoning_effort="low")))
        with self.assertRaises(Rejected):
            validate("control",dict(action="interrupt",payload={},reasoning_effort="high"))


class JournalTests(WorkFixture):
    def test_per_actor_replay_and_cancel(self):
        cmd=change("create",mode="group",actors=["a","b"],topic="q",reasoning_effort={"a":"low","b":"high"})
        key=self.command(cmd)["job"]
        self.reopen()
        self.assertEqual(self.db.detail(key)["reasoning_effort"],cmd["reasoning_effort"])
        self.assertTrue(self.command(cmd)["replay"])
        with self.assertRaisesRegex(WorkError,"conflict"):
            self.command(dict(cmd,reasoning_effort={"b":"low"}))
        with self.assertRaises(ValueError):
            self.command(dict(cmd,reasoning_effort={"third":"low"}))
        step=self.claim(key)
        self.command(change("cancel",job=key))
        self.db.record_cancelled_usage(step,{"reasoning":{"status":"cancelled"}})
        self.assertEqual(self.db.step(key,0)["result"]["reasoning"]["status"],"cancelled")
        self.assertFalse(self.db.finish(step,{"text":"late"},"initial"))


class AdapterTests(IsolatedAsyncioTestCase):
    def llm(self, model="gpt-6-luna"):
        llm=AsyncLLM(model,"https://api.openai.com/v1","synthetic")
        self.addAsyncCleanup(llm.client.close)
        return llm

    async def test_rejection_no_dispatch(self):
        for name in ("gpt-4o","unknown","gpt-6-astra"):
            llm=self.llm(name)
            llm.client=NS()
            turn=ReasoningTurn("none")
            item,=[v async for v in llm.chat_completion([],reasoning=turn)]
            self.assertIsInstance(item,ProviderFailure)
            self.assertIsNone(turn.requests[0]["sent"])
            self.assertEqual(turn.requests[0]["status"],"rejected")

    async def test_reported_not_echo_and_cost(self):
        llm=self.llm()
        usage=dict(input_tokens=100,output_tokens=50,input_tokens_details=dict(cached_tokens=20),
                   output_tokens_details=dict(reasoning_tokens=30))
        stream=FakeStream([evt("response.output_text.delta",delta="ok"),
            evt("response.completed",response=dict(usage=usage,reasoning=dict(effort="medium")))])
        llm.client.responses.create=AsyncMock(return_value=stream)
        turn=ReasoningTurn("high")
        self.assertEqual([v async for v in llm.chat_completion([],reasoning=turn)],["ok"])
        row,=turn.requests
        self.assertEqual((row["mapped"],row["sent"],row["effective"]),("high","high","medium"))
        self.assertEqual((row["reasoning_tokens"],row["cached_tokens"]),(30,20))
        self.assertAlmostEqual(row["estimated_usd"],.0000332,places=9)
        self.assertIsNotNone(row["first_text_ms"])

    async def test_chat_usage_tail_and_unknown(self):
        llm=self.llm("gpt-5.1")
        stream=FakeStream([NS(choices=[NS(delta=NS(content="ok"),finish_reason="stop")]),
            NS(choices=[],usage=dict(prompt_tokens=10,completion_tokens=6,completion_tokens_details=dict(reasoning_tokens=4)))])
        create=llm.client.chat.completions.create=AsyncMock(return_value=stream)
        turn=ReasoningTurn("medium")
        self.assertEqual([v async for v in llm.chat_completion([],reasoning=turn)],["ok"])
        self.assertEqual(create.call_args.kwargs["reasoning_effort"],"medium")
        self.assertNotIn("temperature",create.call_args.kwargs)
        self.assertEqual(turn.requests[0]["reasoning_tokens"],4)
        self.assertIsNone(turn.requests[0]["cached_tokens"])
        self.assertIsNone(turn.requests[0]["effective"])

    async def test_interrupted_and_truncated_never_dispatch_tool(self):
        llm=self.llm()
        for tail,state in [([], "interrupted"),([evt("response.incomplete")],"truncated")]:
            stream=FakeStream([evt("response.output_item.done",item=evt("function_call",call_id="x",
                              name="test",arguments="{}")),*tail])
            llm.client.responses.create=AsyncMock(return_value=stream)
            turn=ReasoningTurn("low")
            item,=[v async for v in llm.chat_completion([],reasoning=turn)]
            self.assertIsInstance(item,ProviderFailure)
            self.assertEqual(turn.requests[0]["status"],state)
            self.assertTrue(stream.closed)

    async def test_cancel_closes_live_stream(self):
        llm=self.llm()
        stream=FakeStream([evt("response.output_text.delta",delta="a")])
        llm.client.responses.create=AsyncMock(return_value=stream)
        turn=ReasoningTurn("high")
        source=llm.chat_completion([],reasoning=turn)
        self.assertEqual(await anext(source),"a")
        await source.aclose()
        self.assertTrue(stream.closed)
        self.assertEqual(turn.requests[0]["status"],"cancelled")

    async def test_parallel_same_call_id_and_opaque_continuation(self):
        llm=self.llm()
        async def respond(**params):
            await asyncio.sleep(0)
            level=params["reasoning"]["effort"]
            if params["input"]:
                self.assertEqual(params["input"][0]["encrypted_content"],"opaque-"+level)
                return FakeStream([evt("response.output_text.delta",delta="ok"),evt("response.completed")])
            item=NS(type="reasoning",model_dump=lambda **kw:dict(type="reasoning",encrypted_content="opaque-"+level,
                                                                 summary=["HIDDEN"]))
            return FakeStream([evt("response.output_item.done",item=item),
                evt("response.output_item.done",output_index=1,item=evt("function_call",call_id="same",name="read",arguments="{}")),
                evt("response.completed")])
        llm.client.responses.create=respond
        async def actor(level):
            turn=ReasoningTurn(level)
            source=llm.chat_completion([],reasoning=turn)
            call,=await anext(source)
            self.assertEqual(turn.requests[0]["status"],"tool_requested")
            self.assertIsNotNone(turn.requests[0]["elapsed_ms"])
            await source.aclose()
            await asyncio.sleep(0)
            history=[dict(role="assistant",tool_calls=[dict(id=call.id,function=vars(call.function))]),
                     dict(role="tool",tool_call_id=call.id,content="answer")]
            self.assertEqual([v async for v in llm.chat_completion(history,reasoning=turn)],["ok"])
            self.assertEqual([r["sent"] for r in turn.requests],[level,level])
            self.assertNotIn("opaque",json.dumps(turn.receipt("completed")))
            self.assertFalse(turn.pending)
        await asyncio.gather(actor("low"),actor("high"))


    async def test_conversation_tool_continuation_and_speech_do_not_share_effort(self):
        from test_multilingual_speech import ConversationTests, footer
        from open_llm_vtuber.conversations.single_conversation import process_single_conversation
        fixture = ConversationTests()
        fixture.setUp()
        self.addCleanup(fixture.temp.cleanup)
        for item in fixture.patches:
            self.addCleanup(item.stop)
        context, _, executor = fixture.context([], tools=True)
        llm = self.llm()
        context.agent_engine._set_llm(llm)
        context.tts_engine = None
        stream = FakeStream([evt("response.output_item.done",item=evt("function_call",
            call_id="test", name="fixture_read", arguments="{}")), evt("response.completed")])
        answer = FakeStream([evt("response.output_text.delta",delta="已讀取。"+footer()),
                             evt("response.completed")])
        speech = FakeStream([evt("response.output_text.delta",delta="ok"), evt("response.completed")])
        create = llm.client.responses.create = AsyncMock(side_effect=[stream,answer,speech])
        async def execute(**kwargs):
            yield dict(type="tool_call_status",status="completed",tool_name="fixture_read",content="synthetic")
            yield dict(type="final_tool_results",results=[dict(role="tool",tool_call_id="test",content="synthetic")])
        executor.execute_tools = execute
        with patch("open_llm_vtuber.conversations.single_conversation.store_history_event_async"):
            await process_single_conversation(context, fixture.send, "fixture", "test",session_emoji="test",
                                              metadata={"reasoning_effort":"high"})
        event, = [e for e in fixture.send.events if e["type"]=="model-usage"]
        self.assertEqual([row["status"] for row in event["requests"]],["tool_requested","completed"])
        self.assertEqual(event["tools"],["completed"])
        self.assertTrue(stream.closed)
        self.assertEqual(create.call_args_list[1].kwargs["input"][-1]["call_id"],"test")
        self.assertEqual([x async for x in context.agent_engine.render_speech_only("synthetic","test")], ["ok"])
        self.assertEqual([call.kwargs["reasoning"]["effort"] for call in create.call_args_list],["high","high","none"])

    async def test_parallel_group_authors_use_signed_overrides(self):
        from open_llm_vtuber.agent_workspace import author
        from kuro_launcher.agent_work_contract import check
        from kuro_launcher.tool_review import sign_workspace, verify_workspace
        cmd=change("create",mode="group",actors=["a","b"],topic="test",reasoning_effort={"a":"low","b":"high"})
        self.assertTrue(check(cmd))
        rid = "1"*32
        from kuro_launcher import tool_review
        with patch.object(tool_review, "_signer", None), patch.dict(os.environ, {tool_review.VERIFY_ENV: tool_review.launcher_verifier()}):
            signature = sign_workspace("test",rid,cmd)
            self.assertTrue(verify_workspace("test",rid,cmd,signature))
            self.assertFalse(verify_workspace("test",rid,dict(cmd,reasoning_effort={}),signature))
        persona = NS(static_text="Test",expression=lambda locale:"",content_digest="fixture",revision=1)
        async def run(actor):
            conf=NS(agent_settings=NS(basic_memory_agent=NS(llm_provider="openai_llm")),
                llm_configs=NS(openai_llm=NS(model_dump=lambda:dict(model="gpt-6.3-astra",llm_api_key="synthetic"))),
                conversation_agent_choice="basic_memory_agent")
            profile=NS(local_only=False,character_config=NS(conf_uid=actor,character_name=actor,agent_config=conf))
            if actor == "a":
                profile.work_default_model = "gpt-6-luna"
            return await author.compose(profile,persona,dict(cmd,evolve=False),dict(actor=actor,phase="write",selfVersion=0),
                [],{},None,{"a":"A","b":"B"},dialogue=dict(previous=[],earlierOmitted=False))
        async def respond(**kw):
            await asyncio.sleep(0)
            return FakeStream([evt("response.output_text.delta",delta=json.dumps(dict(text="ok",speech="ok",takeaway="ok"))),
                               evt("response.completed")])
        with patch("openai.resources.responses.responses.AsyncResponses.create",side_effect=respond):
            results = await asyncio.gather(run("a"),run("b"))
        self.assertEqual([r["reasoning"]["requests"][0]["sent"] for r in results],["low","high"])
        self.assertEqual([r["model"] for r in results],["gpt-6-luna","gpt-6.3-astra"])


    async def test_legacy_group_receipt_keeps_tool_terminals_without_content(self):
        from open_llm_vtuber.conversations.group_conversation import handle_group_member_turn
        async def chat(batch):
            turn = batch.metadata["_reasoning_turn"]
            row = turn.begin(capability("openai_llm", "gpt-6-luna"))
            row.update(status="interrupted")
            for tool, status in [("a","running"),("a","completed"),("b","running")]:
                yield dict(type="tool_call_status", tool_name="fixture", tool_id=tool,
                           status=status, content="private fixture")
        state = NS(conversation_history=["hello"], memory_index={"c":0}, group_queue=[])
        context = NS(character_config=NS(conf_uid="actor",character_name="Synthetic"),
                     history_uid="h",agent_engine=NS(chat=chat))
        send = AsyncMock()
        with patch("open_llm_vtuber.conversations.group_conversation.store_history_event_async") as history:
            await handle_group_member_turn("c", state, {"c":context}, {"c":NS(send_text=send)},
                AsyncMock(), ["c"], None, None, NS(task_list=[]), {"reasoning_effort":"medium"})
        receipt = history.call_args.kwargs["detail"]
        self.assertEqual(receipt["requests"][0]["mapped"], "medium")
        self.assertEqual(receipt["status"], "incomplete")
        self.assertEqual(receipt["tools"], ["completed","unknown"])
        self.assertNotIn("private fixture", str(receipt))
        self.assertEqual(json.loads(send.await_args.args[0])["turn_id"], receipt["turn_id"])

    async def test_partial_chat_call_and_settings_error_fail_closed(self):
        llm=self.llm("gpt-5.1")
        chunk = NS(choices=[NS(finish_reason=None,delta=NS(tool_calls=[
            NS(index=0,id="x",type="function",function=NS(name="write",arguments="{"))]))])
        create=llm.client.chat.completions.create=AsyncMock(return_value=FakeStream([chunk]))
        turn=ReasoningTurn("low")
        failure,=[v async for v in llm.chat_completion([],reasoning=turn)]
        self.assertIsInstance(failure, ProviderFailure)
        self.assertEqual(turn.requests[0]["status"],"interrupted")
        with TemporaryDirectory() as folder, patch.dict(os.environ,KURO_LAUNCHER_SETTINGS_FILE=str(Path(folder)/"absent")):
            turn=role_turn("a","gpt-5.1")
            failure,=[v async for v in llm.chat_completion([],reasoning=turn)]
            self.assertIsInstance(failure,ProviderFailure)
            self.assertEqual(turn.requests[0]["status"],"rejected")
        self.assertEqual(create.await_count,1)
