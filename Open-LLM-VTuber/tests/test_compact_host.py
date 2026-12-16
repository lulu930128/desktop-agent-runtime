"""Real Host entry points with synthetic provider and MCP receipts."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM
from open_llm_vtuber.mcpp import read_jobs
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import DISCOVERY, ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.tool_result import ToolResult, failure_notice, normalize_result
from open_llm_vtuber.mcpp.types import FormattedTool, ToolCallObject, ToolCallFunctionObject
from test_k01_host import BatchInput, FixtureLLM, SentenceOutput, TextData, TextSource, chat_agent

FETCH = read_jobs.WEB
SEARCH = "kuro-web::search_web"
MODES = {"type":"string", "enum":["compact","evidence","debug"], "default":"evidence"}


def envelope(body, **extras):
    data = {"ok":True, "result":body, **extras}
    response = Mock()
    response.model_dump.return_value = {"content":[{"type":"text","text":json.dumps(data)}], "structuredContent":data}
    return normalize_result(response, server_id="kuro-web")


def setup(names, modes=True):
    tools = {}
    for name in names:
        owner, wire = name.split("::")
        props = {"url":{"type":"string"}, "urls":{"type":"array","items":{"type":"string"}},
                 "wait_seconds":{"type":"number","default":2}, "batch_id":{"type":"string"}}
        if modes:
            props["response_mode"] = MODES
        tools[name] = FormattedTool({"type":"object","properties":props,"additionalProperties":False},
            owner, wire_name=wire, canonical_id=name, read_only=True, description=wire + " scope and returned evidence. " * 8)
    manager = ToolManager(*ToolAdapter(SimpleNamespace()).format_tools_for_api(tools), tools)
    client = AsyncMock()
    client.server_registery.split_mode = "split"
    executor = ToolExecutor(client, manager)
    policy = ToolPolicy({"tools":{name:{"mode":"read_only"} for name in names}})
    executor._tool_policy = policy
    return manager, executor, client, policy


async def model_call(executor, selection, name, args):
    selection.descriptors()
    events = [e async for e in executor.execute_tools([{"id":"fixture","name":name,"input":args}], selection.mode, selection)]
    return events[-2], events[-1]["results"][0]


class HostTests(unittest.IsolatedAsyncioTestCase):
    async def test_negotiation_policy_and_one_model_copy(self):
        payload = json.dumps({"text":"ONE-COPY", "sources":["fixture"], "next_offset":87})
        for modern in (True, False):
            for mode in ("OpenAI", "Claude"):
                manager, executor, client, policy = setup([FETCH], modern)
                original_check = policy.check
                policy.check = Mock(wraps=original_check)
                selection = ToolSelection(manager, mode)
                await selection.discover({"load":[FETCH]}, policy)
                client.call_tool.return_value = envelope(payload)
                for explicit in ([None, "evidence", "debug"] if modern else [None]):
                    args = {"url":"https://example.org/"}
                    if explicit:
                        args["response_mode"] = explicit
                    expected = {**args, **({"response_mode":explicit or "compact"} if modern else {})}
                    for direct in (True,False):
                        policy.check.reset_mock()
                        if direct:
                            err, text, _, _ = await executor.run_single_tool(FETCH, "one", args)
                            self.assertFalse(err)
                        else:
                            event, result = await model_call(executor, selection, FETCH, args)
                            self.assertTrue(event["result_received"])
                            if mode == "Claude":
                                text = result["content"][0]["text"]
                            else:
                                text = AsyncLLM._responses_input([result])[0]["output"]
                        self.assertEqual(json.loads(text), json.loads(payload))
                        self.assertEqual(client.call_tool.await_args.kwargs["tool_args"], expected)
                        self.assertIn(expected, [call.args[1] for call in policy.check.call_args_list])
                    self.assertEqual("response_mode" in args, bool(explicit))
        result = envelope(payload, ok=False, code="provider_unavailable", limits=["partial"], password="never-display")
        for text in (result.model_text(), str(result.claude_content())):
            self.assertEqual(text.count("ONE-COPY"), 1)
            for key in ("partial", "provider_unavailable"):
                self.assertIn(key, text)
            self.assertNotIn("never-display", text)

    async def test_batch_reference_keeps_all_results_and_host_url_grants(self):
        manager, executor, client, policy = setup([FETCH])
        executor._tool_policy = ToolPolicy({"tools":{FETCH:{"mode":"read_only","url_args":["url"]}},
                                            "web":{"blocked_hostnames":["private.example"]}})
        args = {"urls":["https://public.example/a","https://public.example/b"], "wait_seconds":0}
        self.assertTrue(executor.check_call(FETCH,args).allowed)
        denied = dict(args,urls=[args["urls"][0],"https://private.example/"])
        self.assertTrue((await executor.run_single_tool(FETCH,"denied",denied))[0])
        client.call_tool.assert_not_awaited()
        pending = envelope(json.dumps(dict(execution="batch", complete=False, batch_id="original",poll={"batch_id":"original"})))
        rows = [{"index":0,"ok":True,"result":"one"},{"index":1,"ok":False,"error":"upstream_read_failed"}]
        client.call_tool.side_effect = [pending, envelope(json.dumps({"complete":True,"results":rows}))]
        err, text, _, _ = await executor.run_single_tool(FETCH, "read", args)
        self.assertFalse(err)
        self.assertEqual(json.loads(text)["results"],rows)
        self.assertEqual([c.kwargs["tool_args"] for c in client.call_tool.await_args_list],[
            {**args,"response_mode":"compact"}, {"batch_id":"original","response_mode":"compact","wait_seconds":2}])

    async def test_directory_cost_paging_language_and_versions(self):
        family = ["omi-search::omi_open_tw_workspace"+suffix for suffix in ("", "_v2", "_v3", "_v4")]
        project = "project-workspace::analyze_code"
        names = [*family, project, SEARCH, *[f"fixture::capability_{i:03d}" for i in range(120)]]
        manager, executor, _, policy = setup(names)
        manager.tools[family[-1]].description = "Open the current Taiwan workspace for new tasks."
        selection = ToolSelection(manager,"OpenAI")
        old = len(json.dumps(await selection.discover({}, policy),ensure_ascii=False))
        async def browse(args):
            _, result = await model_call(executor, selection, DISCOVERY, args)
            return json.loads(result["content"])
        compact = await browse({})
        self.assertLess(len(json.dumps(compact)),old // 8)
        self.assertNotIn("matches",compact)
        page = await browse({"service":"fixture"})
        self.assertEqual(len(page["matches"]),12)
        more = await browse({"service":"fixture","offset":page["next_offset"]})
        self.assertFalse({r["name"] for r in page["matches"]} & {r["name"] for r in more["matches"]})
        miss = await browse({"query":"不存在xyz"})
        self.assertFalse(miss.get("available_on_miss"))
        for query in ("定義", "依存関係"):
            sel = ToolSelection(manager, "OpenAI")
            _, result = await model_call(executor,sel,DISCOVERY,{"query":query})
            self.assertIn(project, [r["name"] for r in json.loads(result["content"])["matches"]])
        tw = await browse({"service":"omi-search"})
        self.assertEqual(tw["matches"][0]["name"],family[-1])
        self.assertTrue(tw["matches"][0]["recommended"])
        self.assertEqual({r["alternative"] for r in tw["matches"][1:]},{family[-1]})
        for name in (family[1],project):
            await browse({"load":[name],"mode":"append"})
        self.assertEqual(selection.names,[family[1],project])
        await browse({"mode":"replace","service":"omi-search","load":[family[2]]})
        self.assertEqual(selection.names,[project,family[2]])
        print("discovery fixture chars legacy / compact", old,len(json.dumps(compact)))

    async def test_scoped_study_directory_preserves_wire_fields_and_grants(self):
        summary = "japanese-study::study_get_summary"
        search = "japanese-study::study_search_items"
        check = "english-study::approval_fixture"
        hidden = "english-study::disabled_fixture"
        manager, executor, _, _ = setup([summary, search, check, hidden])
        manager.tools[search].input_schema["properties"] = {"sha256": {"type": "string"}, "fingerprint": {"type": "string"}}
        policy = ToolPolicy({"tools": {summary: {"mode": "read_only"}, search: {"mode": "read_only"},
                                        check: {"mode": "confirm"}, hidden: {"mode": "disabled"}}})
        selection = ToolSelection(manager, "OpenAI")
        rows = (await selection.discover({"query": "日本語 單字", "detail": "full"}, policy))["matches"]
        match = next(row for row in rows if row["name"] == search)
        self.assertEqual(match["parameters"], ["sha256", "fingerprint"])
        self.assertIn("搜尋", match["usage"])
        args = {"detail": "tools", "service": "english-study", "available_only": True}
        rows = (await selection.discover(args, policy))["matches"]
        self.assertEqual([(r["name"], r["reason_code"]) for r in rows], [(check, "confirmation_required")])
        rows = (await selection.discover(dict(args, available_only=False), policy))["matches"]
        self.assertEqual({r["name"] for r in rows}, {check, hidden})
        result = await selection.discover(dict(args, load=[hidden]), policy)
        self.assertEqual(result["unavailable"], [hidden])
        self.assertNotIn(hidden, selection.names)

    async def test_single_public_http_and_timeout_receipts(self):
        manager, executor, client, policy = setup([FETCH])
        selection = ToolSelection(manager, "OpenAI")
        await selection.discover({"load": [FETCH]}, policy)
        for code, status, expected_notice in (
            ("fetch_timeout", None, False), ("http_status_unavailable", 404, False),
            ("http_status_unavailable", 503, False), ("source_auth_denied", 403, True),
            ("http_status_unavailable", 401, True), ("unrecognized_failure", None, True),
        ):
            body = {"execution": "failed", "error": code}
            if status is not None:
                body["http_status"] = status
            client.call_tool.return_value = envelope(json.dumps(body), ok=False, code=code)
            event, result = await model_call(executor, selection, FETCH, {"url": "https://example.org/missing"})
            self.assertEqual(event["status"], "error")
            self.assertTrue(event["result_received"])
            self.assertIn(code, result["content"])
            self.assertEqual(bool(failure_notice(event)), expected_notice, code)
            self.assertTrue(failure_notice(dict(event, read_only=False)))
            self.assertTrue(failure_notice(dict(event, outcome="result_unknown")))
            if status is not None:
                self.assertIn({"http_status": str(status)}, event["source_fields"])
            if status in (401, 403):
                self.assertEqual(event["reason_code"], "source_auth_denied")

    async def test_partial_read_failure_in_model_and_activity_only(self):
        manager, executor, client, _ = setup([SEARCH])
        client.call_tool.return_value = envelope("insufficient source evidence", ok=False, code="provider_unavailable")
        llm = FixtureLLM()
        agent = chat_agent(llm, manager, executor)
        incoming=[]
        async def respond(messages, system, tools=None):
            incoming.append(str(messages[-1]))
            if len(incoming) < 3:
                name, args = (DISCOVERY, {"load":[SEARCH]}) if len(incoming)==1 else (manager.tools[SEARCH].api_name,{})
                yield [ToolCallObject(id=str(len(incoming)),function=ToolCallFunctionObject(name,json.dumps(args)))]
            else:
                self.assertIn("provider_unavailable", incoming[-1])
                yield "公開查詢未取得可驗證的來源。"
        llm.chat_completion=respond
        events=[e async for e in agent.chat(BatchInput([TextData(TextSource.INPUT,"請搜尋公開文件")]))]
        display="".join(e.display_text.text for e in events if isinstance(e,SentenceOutput))
        self.assertIn("未取得",display)
        self.assertNotIn("已收到服務回覆",display+str(agent._memory))
        self.assertTrue(any(isinstance(e,dict) and e.get("reason_code")=="provider_unavailable" for e in events))
        for event in (dict(reason_code="source_auth_denied"),dict(outcome="result_unknown"),
                      dict(reason_code="confirmation_cancelled"),dict(read_only=False)):
            self.assertTrue(failure_notice({"status":"error","stage":"owner","reason_code":"provider_unavailable",
                "execution_status":"failed","read_only":True,"result_received":True,**event}))
