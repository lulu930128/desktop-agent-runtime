"""A loopback owner unknown to production, reached via the character's real settings."""
import asyncio
import json
import socket
import os
import tempfile
import threading
import unittest
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp.types import ServerNotification, ToolListChangedNotification
from test_persona_runtime import config
from test_k01_host import chat_agent, FixtureLLM, BatchInput, TextData, TextSource, SentenceOutput
from kuro_launcher.tool_policy_settings import ToolPolicySettings
from open_llm_vtuber.service_context import ServiceContext
from open_llm_vtuber.mcpp.tool_manager import ToolSelection
from open_llm_vtuber.mcpp.types import ToolCallObject, ToolCallFunctionObject

OWNER = "orchard-observatory"
PEER = "Boreal fixture"
WIRE = "fruit.window"
NAME = OWNER + "::" + WIRE


class RegistryJourney(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cfg = config("kuro")
        stack = ExitStack()
        self.addCleanup(stack.close)
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.callback(os.chdir, Path.cwd())
        os.chdir(temp)
        stack.enter_context(patch.dict(os.environ, KURO_TOOL_POLICY_PATH=str(temp/"tool_policy.json"),
                                      KURO_MEMORY_ROOT=str(temp/"memory")))
        state = self
        self.version = 1
        self.calls, self.pages = [], []
        self.peer = PEER
        self.drop = False

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send_json(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type","application/json")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.send_json(405, {})

            def do_POST(self):
                r = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if "id" not in r:
                    return self.send_json(202,{})
                args = r.get("params",{})
                if r["method"] == "initialize":
                    result = dict(protocolVersion=args["protocolVersion"], capabilities={"tools":{"listChanged":True}},
                                  serverInfo=dict(name=state.peer,version=str(state.version)), instructions="Keep frost notes")
                elif r["method"] == "tools/list":
                    cursor = args.get("cursor")
                    state.pages.append((self.path,cursor))
                    empty = dict(type="object",properties={})
                    if cursor:
                        result = dict(tools=[dict(name="old" if state.version==1 else "renamed",inputSchema=empty),
                                             dict(name="panel",inputSchema=empty,_meta={"ui":{"visibility":["app"]}})])
                    else:
                        row = dict(name=WIRE, inputSchema=empty, annotations={"readOnlyHint":True})
                        if state.version == 1:
                            row["outputSchema"] = dict(type="object",required=["petals"])
                        else:
                            row["inputSchema"] = dict(type="object",required=["count"],properties={
                                "count":{"type":"integer"},"open":{"type":"boolean"},"bins":{"type":"array"}})
                        result = dict(tools=[row],nextCursor="last")
                else:
                    state.calls.append((self.path,args))
                    if state.drop:
                        self.close_connection = True
                        return
                    result = dict(content=[],structuredContent={"petals":"FROST"} if state.version==1 else {"husk":"NEW"})
                    if args["arguments"].get("count")==9:
                        result.update(isError=True,structuredContent={"refusal":"WINDOW_CLOSED"})
                self.send_json(200,dict(jsonrpc="2.0",id=r["id"],result=result))

        http = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        stack.callback(http.server_close)
        stack.callback(http.shutdown)
        owners = [OWNER,"neighbor"]
        servers = {n:dict(transport="streamable_http",expected_name=PEER,
                          url=f"http://127.0.0.1:{http.server_port}/{n}") for n in owners}
        Path("mcp_servers.json").write_text(json.dumps(dict(mcp_servers=servers)))
        Path("tool_policy.json").write_text(json.dumps(dict(default_mode="blocked",tools={},owner_services=owners)))
        basic = cfg.character_config.agent_config.agent_settings.basic_memory_agent
        self.assertTrue(basic.use_mcpp)
        # Only these connections exist in the isolated registry. Include one disabled role entry.
        basic.mcp_enabled_servers.extend(owners)
        self.ctx = ServiceContext()
        await self.ctx._init_mcp_components(basic.use_mcpp,basic.mcp_enabled_servers)
        self.executor = self.ctx.tool_executor
        self.manager = self.ctx.tool_manager
        self.client = self.ctx.mcp_client
        self.policy = self.executor._tool_policy

    async def run_call(self, selection, name, args):
        return [e async for e in self.executor.execute_tools([dict(name=name,id="case",input=args)],"OpenAI",selection)]

    async def test_chat_and_launcher_policy(self):
        self.assertIn(NAME,self.manager.tools)
        self.assertNotIn(OWNER+"::panel",self.manager.tools)
        alias = self.manager.tools[NAME].api_name
        self.assertNotEqual(alias,self.manager.tools["neighbor::"+WIRE].api_name)
        settings = ToolPolicySettings(Path("tool_policy.json"))
        for enabled in (False,True):
            inv = self.executor.inventory()
            settings.update(dict(name=NAME,enabled=enabled,expectedDigest=inv["policy_digest"]),confirmed=True,inventory=inv)
            row = next(r for r in self.executor.inventory()["tools"] if r["name"]==NAME)
            self.assertEqual(row["allowed"],enabled)
            if not enabled:
                self.assertTrue((await self.executor.run_single_tool(NAME,"disabled",{}))[0])
                self.assertFalse(self.calls)
        llm = FixtureLLM()
        agent = chat_agent(llm,self.manager,self.executor)
        async def respond(messages,system,tools):
            llm.calls.append(str(messages[-1]))
            if len(llm.calls)==1:
                yield [ToolCallObject(id="a",function=ToolCallFunctionObject("kuro_discover",json.dumps({"load":[NAME], "detail":"full"})))]
            elif len(llm.calls)==2:
                self.assertIn("Keep frost notes",llm.calls[-1])
                self.assertIn("petals",llm.calls[-1])
                yield [ToolCallObject(id="b",function=ToolCallFunctionObject(alias,"{}"))]
            else:
                self.assertIn("FROST",llm.calls[-1])
                yield "FROST。"
        llm.chat_completion = respond
        events = [e async for e in agent.chat(BatchInput([TextData(TextSource.INPUT,"查詢果園")]))]
        self.assertIn("FROST","".join(e.display_text.text for e in events if isinstance(e,SentenceOutput)))
        self.assertEqual(self.calls,[("/"+OWNER,dict(name=WIRE,arguments={}))])

    async def test_notification_drift_reconnect_and_identity(self):
        turn = ToolSelection(self.manager,"OpenAI")
        await turn.discover({"load":[NAME,OWNER+"::old"]},self.policy)
        turn.descriptors()
        async with self.client:
            await self.run_call(turn,NAME,{})
            session = self.client.active_sessions[OWNER]
            await session._received_notification(ServerNotification(root=ToolListChangedNotification(method="notifications/tools/list_changed")))
            self.version = 2
            self.assertFalse(self.manager.inventory(self.policy)["services"][OWNER]["connected"])
            await turn.discover({"load":[NAME]},self.policy)
            self.assertIn(OWNER+"::renamed",self.manager.tools)
            self.assertNotIn(OWNER+"::old",self.manager.tools)
            self.assertEqual(len([p for p in self.pages if p[0]=="/neighbor"]),2)
            self.assertEqual((await self.run_call(turn,NAME,{}))[-2]["reason_code"],"schema_changed")
            turn.descriptors()
            await self.run_call(turn,OWNER+"::old",{})
            args = {"count":0,"open":False,"bins":[]}
            event = (await self.run_call(turn,NAME,args))[-2]
            self.assertIn("NEW",event["content"])
            self.assertEqual(event["status"],"completed")
            self.assertEqual(self.calls[-1][1]["arguments"],args)
            self.assertEqual(len(self.calls),2)
            pages = len(self.pages)
            error = (await self.run_call(turn,NAME,{"count":9}))[-2]
            self.assertIn("WINDOW_CLOSED",error["content"])
            self.assertEqual(error["status"],"error")
            self.assertEqual(len(self.pages),pages)
        self.peer = "impostor"
        await turn.discover(dict(refresh=True,service=OWNER),self.policy)
        self.assertNotIn(NAME,self.manager.tools)
        self.assertIn("neighbor::"+WIRE,self.manager.tools)
        self.peer = PEER
        await turn.discover(dict(refresh=True,service=OWNER,load=[NAME]),self.policy)
        self.assertEqual(turn.names,[NAME])

    async def test_offline_http_owner_recovers_without_a_tool_replay(self):
        registry = self.manager.adapter.server_registery
        server = registry.get_server(OWNER)
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0))
            with patch.object(server, "url", f"http://127.0.0.1:{closed.getsockname()[1]}/{OWNER}"):
                await self.manager.refresh([OWNER])
        self.assertNotIn(NAME, self.manager.tools)
        offline = self.manager.adapter.discovery_results[OWNER]
        self.assertEqual(offline.reason, "transport_offline")
        turn = ToolSelection(self.manager, "OpenAI")
        event = (await self.run_call(turn, "kuro_discover", {"service": OWNER}))[-2]
        self.assertEqual(event["reason_code"], "transport_offline")
        self.assertFalse(event["may_have_executed"])
        offline.retry_after = 0
        await self.manager.refresh_changed(["neighbor"])
        self.assertNotIn(NAME, self.manager.tools)
        pages = len(self.pages)
        await asyncio.gather(self.manager.refresh_changed(), self.manager.refresh_changed([OWNER]))
        self.assertEqual(len(self.pages) - pages, 2)
        self.assertIn(NAME, self.manager.tools)
        self.assertFalse(self.calls)
        await turn.discover({"service": OWNER, "load": [NAME]}, self.policy)
        turn.descriptors()
        async with self.client:
            self.assertEqual((await self.run_call(turn, NAME, {}))[-2]["status"], "completed")
        self.assertEqual(len(self.calls), 1)

    async def test_failed_call_invalidates_and_reopens_without_retry(self):
        turn = ToolSelection(self.manager, "OpenAI")
        await turn.discover({"load":[NAME]}, self.policy)
        turn.descriptors()
        async with self.client:
            self.peer = "impostor"
            bad = (await self.run_call(turn, NAME, {}))[-2]
            self.assertFalse(bad["may_have_executed"])
            self.assertFalse(self.calls)
            inv = self.executor.inventory()
            self.assertFalse(inv["services"][OWNER]["connected"])
            self.assertFalse(any(r["name"] == NAME and r["allowed"] for r in inv["tools"]))
            self.assertTrue(inv["services"]["neighbor"]["connected"])
            self.peer = PEER
            await turn.discover(dict(service=OWNER, refresh=True, load=[NAME]), self.policy)
            turn.descriptors()
            self.assertIn("FROST", (await self.run_call(turn, NAME, {}))[-2]["content"])
            old = self.client.active_sessions[OWNER]
            self.drop = True
            lost = (await self.run_call(turn, NAME, {}))[-2]
            self.assertFalse(lost["result_received"])
            self.assertEqual(len(self.calls), 2)
            self.drop = False
            await turn.discover(dict(service=OWNER, refresh=True, load=[NAME]), self.policy)
            turn.descriptors()
            self.assertIn("FROST", (await self.run_call(turn, NAME, {}))[-2]["content"])
            self.assertIsNot(old, self.client.active_sessions[OWNER])
            self.assertEqual(len(self.calls), 3)

    async def test_encoded_owner_never_inherits_neighbor_permission(self):
        from open_llm_vtuber.mcpp.tool_identity import canonical_id, split_identity
        from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
        names = ["orchard lab", "orchard%20lab", "果園"]
        servers = json.loads(Path("mcp_servers.json").read_text())["mcp_servers"]
        Path("mcp_servers.json").write_text(json.dumps({"mcp_servers":{n:servers[OWNER] for n in names}}))
        await self.ctx._init_mcp_components(True, names)
        manager = self.ctx.tool_manager
        for granted in names:
            policy = ToolPolicy(dict(tools={}, owner_services=[granted]))
            turn = ToolSelection(manager,"OpenAI")
            for name in names:
                key = canonical_id(name,WIRE)
                self.assertEqual(split_identity(key),(name,WIRE))
                result = await turn.discover(dict(service=name,load=[WIRE]),policy)
                self.assertEqual(key in result["loaded"], name==granted)
                self.assertEqual(policy.check(key,{}).allowed, name==granted)

    async def test_executor_refresh_retires_sdk_transport_before_reselection(self):
        import asyncio
        def sessions():
            return {task for task in asyncio.all_tasks() if task.get_name()=="mcp-session:"+OWNER}
        turn = ToolSelection(self.manager,"OpenAI")
        async with self.executor.turn_session():
            for version in (1,2,2):
                self.version = version
                prior = sessions()
                result = await self.run_call(turn,"kuro_discover",dict(service=OWNER,refresh=True,load=[NAME]))
                self.assertEqual(result[-2]["reason_code"],"discovered")
                self.assertTrue(all(task.done() for task in prior))
                self.assertFalse(sessions())
                alias = turn.descriptors()[-1]["function"]["name"]
                result = await self.run_call(turn,alias,{} if version==1 else {"count":0})
                self.assertIn("FROST" if version==1 else "NEW",result[-2]["content"])
                self.assertEqual(len(sessions()),1)
        self.assertFalse(sessions())
        self.assertEqual(len(self.calls),3)
