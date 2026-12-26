"""Private workspace regression. Synthetic actors, local temp History and scripted provider/MCP."""
import asyncio
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from fastapi import FastAPI
import httpx
import launcher_qt  # noqa: F401
from open_llm_vtuber import routes, chat_history_manager
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent, OpenAICompatibleAsyncLLM
from open_llm_vtuber.agent_workspace.receipts import Receipts
from open_llm_vtuber.agent_workspace.gateway import Gateway
from open_llm_vtuber.agent_workspace.records import WorkError
from open_llm_vtuber.agent_workspace.store import Journal
from open_llm_vtuber.conversations import single_conversation as single
from open_llm_vtuber.desktop_sessions import AgentSocket
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.tool_result import ToolResult
from open_llm_vtuber.mcpp.types import ToolCallFunctionObject, ToolCallObject, FormattedTool, DiscoveryResult
from open_llm_vtuber.service_context import ServiceContext
from open_llm_vtuber.websocket_handler import WebSocketHandler


class Socket:
    def __init__(self):
        self.events = []

    async def send_text(self, raw):
        self.events.append(json.loads(raw))


def uid():
    return str(uuid4())


class WorkspaceTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = stack = ExitStack()
        self.addCleanup(stack.close)
        root = self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.callback(os.chdir, Path.cwd())
        os.chdir(root)
        stack.enter_context(patch.dict(os.environ, {"KURO_MEMORY_ROOT": str(root / "memory"),
            "KURO_LAUNCHER_SETTINGS_FILE": "", "KURO_PERSONAL_EXPERIENCE_CONFIG": "",
            "KURO_AGENT_WORK_FILE": str(root / "work.sqlite3"), "LOCALAPPDATA": str(root),
            "KURO_CORE_URL": "", "KURO_PROJECTS_DIR": str(root / "projects")}))
        stack.enter_context(patch.object(single, "finish_pending_turns", return_value=(False, [])))
        stack.enter_context(patch.object(single, "formation_policy_digest", return_value=""))
        stack.enter_context(patch.object(single, "_load_tts_pronunciation_entries", return_value=[]))
        stack.enter_context(patch.object(single, "_load_speech_style_prompt", return_value=""))
        stack.enter_context(patch("kuro_launcher.config.read_chat_speech_settings", return_value={
            "settings": dict(route="dual_lane", policy="summary", locale="ja-JP")}))
        policy = ToolPolicy({"owner_services": ["omi-search", "project-workspace", "japanese-study"]})
        stack.enter_context(patch.object(ToolPolicy, "load_default", return_value=policy))
        self.calls = []
        self.delay = asyncio.Event()
        self.delay.set()
        self.entered = asyncio.Event()
        self.mode = "fresh"
        self.qt = Socket()
        self.kuro = self.context("kuro")
        self.yuki = self.context("yuki")
        self.host = host = WebSocketHandler(self.kuro)
        self.desktop = d = host.desktop
        d.profiles = {"yuki": self.yuki.config}
        d.channels = {"qt": {"kuro": "qt", "yuki": "peer"}}
        d.parents = {"peer": "qt"}
        host.client_contexts.update(qt=self.kuro, peer=self.yuki)
        host.client_connections.update(qt=self.qt, peer=AgentSocket(self.qt, "yuki"), pet=Socket())
        host.client_roles.update(qt="qt-primary", peer="qt-primary", pet="pet-presentation")
        d.pet_actors["pet"] = "kuro"
        self.app = app = FastAPI()
        with patch.object(routes, "WebSocketHandler", return_value=host):
            app.include_router(routes.init_client_ws_route(self.kuro))
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        self.g = d.gateway
        self.assertIsNotNone(self.g)
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:23456")
        self.addAsyncCleanup(self.http.aclose)
        self.headers = {"authorization": "Bearer " + (root / "Kuro/workspace.token").read_text()}

    def context(self, actor):
        ctx = ServiceContext()
        ctx.character_config = NS(conf_uid=actor, character_name=actor, active_project_id="", avatar="",
            human_name="tester", persona_prompt=actor, live2d_model_name="test", project_prompt_path="",
            tool_prompt_path="", response_style_prompt_path="")
        ctx.system_config = NS(tool_prompts={}, thinking_power="normal")
        ctx.config = NS(character_config=ctx.character_config, local_only=False)
        ctx.persona = NS(static_text="persona-" + actor)
        ctx.persona_status = lambda: {}
        ctx.system_prompt = "persona-" + actor
        ctx.live2d_model = NS(extract_emotion=lambda text: [])
        ctx.history_uid = chat_history_manager.create_new_history(actor)
        llm = object.__new__(OpenAICompatibleAsyncLLM)
        llm.model = "fixture"
        llm.base_url = "https://api.openai.com/v1"
        llm.client = NS(base_url=llm.base_url)
        async def stream(messages, system, tools=None, **kw):
            self.calls.append((actor, system, list(messages), tools))
            self.entered.set()
            await self.delay.wait()
            if "台積電" in str(messages[-1]) and messages[-1]["role"] == "user":
                name = tools[1]["function"]["name"]
                arguments = (dict(symbol="2330", market="TW", payload_level="compact", realtime_policy="cache_only")
                             if self.mode == "compact" else dict(question="今天台積電怎麼樣？"))
                yield [ToolCallObject(id="turn-call", function=ToolCallFunctionObject(name, json.dumps(arguments)))]
            else:
                yield "測試回覆 " + actor + (" OMI 123" if "台積電" in str(messages) else "")
        llm.chat_completion = stream
        registry = ctx.mcp_server_registery = NS(servers={name: NS(allowed_tools=None, require_read_only=False)
            for name in ("omi-search", "project-workspace", "japanese-study", "extra")})
        adapter = ToolAdapter(registry)
        name = "omi-search::omi_ask"
        wires = {name: FormattedTool({"type": "object", "properties": {"question": {"type": "string"}}},
                 "omi-search", read_only=True, canonical_id=name, wire_name="omi_ask")}
        ctx.tool_manager = ToolManager(*adapter.format_tools_for_api(wires), wires)
        ctx.tool_manager.bind_discovery(adapter, list(registry.servers)[:3])
        client = ctx.mcp_client = AsyncMock()
        async def call(**kwargs):
            if self.mode == "compact":
                return ToolResult(structured_content=self.owner_envelope())
            if self.mode == "offline":
                return ToolResult(status="failed", is_error=True, result_received=False, reason_code="transport_offline")
            return ToolResult(structured_content=dict(contract_version="omi.decision.v4", answer_ready=True,
                target=dict(id="2330"), quote_time=datetime.now(timezone.utc).isoformat(),
                market_session="fixture", price=123, freshness=self.mode, is_realtime=self.mode=="fresh"))
        client.call_tool.side_effect = call
        ctx.tool_executor = ToolExecutor(client, ctx.tool_manager, actor=actor)
        ctx.agent_engine = BasicMemoryAgent(llm, ctx.system_prompt, ctx.live2d_model,
            tool_manager=ctx.tool_manager, tool_executor=ctx.tool_executor, use_mcpp=True)
        ctx.agent_engine._short_term_memory_token_budget = 20
        return ctx

    async def api(self, op, args=None, *, write=False, request=None, status=200, qt=False):
        body = dict(op="ai." + op, args=args or {})
        if write or request:
            body["id"] = request or uid()
        headers = {**self.headers, **({"x-kuro-source": "qt"} if qt else {})}
        r = await self.http.post("/launcher/workspace", json=body, headers=headers)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    async def finish(self, receipt):
        actor = receipt["actor"]
        if actor in self.g.active:
            await asyncio.wait_for(asyncio.shield(self.g.active[actor][0]), 10)
        result = await self.api("receipt", dict(actor=actor, request=receipt["id"]))
        self.assertEqual(result["state"], "finished", result)
        return result

    async def project(self, **patch):
        return (await self.api("projectUpdate", dict(action="create", patch={"name":"stock", **patch}), write=True))["project"]

    async def test_web_calendar_offer_is_scoped_and_never_dispatches(self):
        from mcp.types import Tool
        from open_llm_vtuber.mcpp.mcp_client import MCPClient
        from open_llm_vtuber.mcpp.operation_journal import OperationJournal
        from calendar_fixture import create
        name = "kuro-schedule::google_write"
        policy = ToolPolicy({"tools": {name: {"mode": "confirm", "category": "schedule"}}})
        self.stack.enter_context(patch.object(ToolPolicy, "load_default", return_value=policy))
        journal = Journal(self.root / "calendar-test.sqlite3")
        self.addCleanup(journal.close)
        for actor, ctx in (("kuro", self.kuro), ("yuki", self.yuki)):
            registry = ctx.mcp_server_registery
            registry.servers["kuro-schedule"] = NS(allowed_tools=None, require_read_only=False)
            adapter = ToolAdapter(registry)
            wires = {name: FormattedTool({"type": "object"}, "kuro-schedule", canonical_id=name,
                                         wire_name="google_write")}
            adapter.discovery_results["kuro-schedule"] = DiscoveryResult("kuro-schedule",
                tools=[Tool(name="google_write", inputSchema={"type": "object"})], complete=True)
            manager = ToolManager(*adapter.format_tools_for_api(wires), wires)
            manager.bind_discovery(adapter, ["kuro-schedule"])
            ctx.tool_manager = ctx.agent_engine._tool_manager = manager
            client = AsyncMock(spec=MCPClient)
            executor = ToolExecutor(client, manager, actor=actor)
            executor.bind_operations(OperationJournal(journal), actor)
            ctx.tool_executor = ctx.agent_engine._tool_executor = executor
            body = create(summary="fixture " + actor)
            seen = []

            async def stream(messages, system, tools=None, **kw):
                seen.append(tools)
                if len(seen) == 1:
                    fn, args = "kuro_discover", {"load": [name]}
                elif len(seen) == 2:
                    fn, args = tools[1]["function"]["name"], body
                else:
                    yield "請核對行程草稿。"
                    return
                yield [ToolCallObject(id=uid(), function=ToolCallFunctionObject(fn, json.dumps(args)))]

            ctx.agent_engine._llm.chat_completion = stream
            result = await self.finish(await self.api("send", dict(actor=actor, message="請新增行程"), write=True))
            self.assertEqual(result["calendarDraft"]["operationId"], body["operationId"])
            self.assertEqual(result["tools"][-1]["evidence"]["reason_code"], "confirmation_unavailable")
            thread = await self.api("get", dict(actor=actor, history=result["history"]))
            self.assertEqual(thread["receipts"][0]["calendarDraft"], result["calendarDraft"])
            self.assertNotIn("primary-test", json.dumps(result["calendarDraft"]))
            self.assertFalse(getattr(ctx.agent_engine, "web_calendar_offer", None))
            client.call_tool.assert_not_called()

    async def test_slow_owner_probe_and_unavailable_capability(self):
        llm = self.kuro.agent_engine._llm
        llm.model = "demo"
        from open_llm_vtuber.agent.stateless_llm.reasoning import Capability
        async def slow():
            await asyncio.sleep(3.1)
            return Capability("demo", status="supported", levels=("low",))
        async def unavailable():
            raise TimeoutError()
        point = dict(actor="kuro")
        with patch.object(llm, "discover_reasoning", slow, create=True):
            settings = await self.api("settings", point)
            self.assertEqual(settings["capabilities"]["models"][0]["levels"], ["low"])
        with patch.object(llm, "discover_reasoning", unavailable, create=True):
            settings = await self.api("settings", point)
            self.assertEqual(settings["capabilities"]["models"][0]["status"], "unknown")
            await self.api("send", dict(point, message="test", turn=dict(thinking="low")), write=True, status=400)
        with patch.object(llm, "discover_reasoning", create=True) as probe:
            await self.api("settingsUpdate", dict(point, scope="role", patch=dict(style="test")), write=True)
            await self.finish(await self.api("send", dict(point, message="test"), write=True))
            probe.assert_not_called()

    def managed_models(self):
        from open_llm_vtuber.agent_workspace import turn_models
        from open_llm_vtuber.agent.stateless_llm.reasoning import capability
        names = ("gpt-6-luna", "gpt-6.1-sol", "gpt-6.3-astra")
        provider = NS(models=names, probes=0)
        async def probe(**kwargs):
            provider.probes += 1
            if provider.models is None:
                raise TimeoutError()
            async def page():
                for name in provider.models:
                    yield NS(id=name)
            return page()
        self.stack.enter_context(patch.object(turn_models, "launcher", return_value=(None, names, names)))
        for ctx in (self.kuro, self.yuki):
            llm = ctx.agent_engine._llm
            llm.model = names[1]
            llm.reasoning_capability = capability("openai_llm", llm.model)
            llm.client.with_options = lambda **kw: NS(models=NS(list=probe))
        return provider

    async def test_web_account_first_offline_cache_recovery(self):
        provider = self.managed_models()
        actor = dict(actor="kuro")
        llm = self.kuro.agent_engine._llm
        names, provider.models = provider.models, None
        from open_llm_vtuber.agent_workspace import local_choices
        local = dict(id="ollama:test", name="test", provider="ollama", levels=["off","on"],
                     status="supported", selectable=True)
        self.stack.enter_context(patch.object(local_choices, "catalog", AsyncMock(return_value=[local])))
        s = await self.api("settings", actor)
        self.assertEqual(s["effective"]["model"], local["id"])
        self.assertEqual(s["sources"]["model"], "local_fallback")
        self.assertEqual(s["fallbackFrom"], llm.model)
        self.assertFalse(self.g.store.read(("selection","kuro")))
        self.assertEqual(provider.probes, 1)
        provider.models = names
        del llm._model_list_cache
        recovered = await self.api("settings", actor)
        self.assertEqual(recovered["effective"]["model"], llm.model)
        self.assertEqual(recovered["version"], s["version"])
        self.g.store.put(("model_draw","kuro"), {"model":names[-1]})
        inherited = await self.api("settings", actor)
        self.assertEqual(inherited["effective"]["model"], names[-1])
        self.assertEqual(inherited["sources"]["model"], "previous")
        self.assertNotIn("randomModels", recovered["capabilities"])

    async def test_web_selection_restart_qt_scope_and_payload(self):
        provider = self.managed_models()
        actor = dict(actor="kuro")
        luna, qt, astra = provider.models
        s = await self.api("settings", actor)
        change = dict(actor, scope="selection", settingsVersion=s["version"], patch=dict(model=astra, thinking="max"))
        request = uid()
        saved = await self.api("settingsUpdate", change, request=request)
        self.assertEqual(await self.api("settingsUpdate", change, request=request), saved)
        await self.api("settingsUpdate", change, write=True, status=409)
        await self.api("settingsUpdate", change, write=True, status=400, qt=True)
        await self.api("send", dict(actor, message="old", settingsVersion=s["version"]), write=True, status=409)
        local = await self.api("settings", actor, qt=True)
        self.assertEqual(local["effective"]["model"], qt)
        local_turn = await self.finish(await self.api("send", dict(actor, message="qt"), write=True, qt=True))
        self.assertEqual(local_turn["settings"]["model"], qt)
        self.g.store.db.close()
        self.g.store = Receipts(self.root / "work.workspace.sqlite3")
        self.assertEqual((await self.api("settings", actor))["version"], saved["version"])
        self.assertFalse((await self.api("settings", dict(actor="yuki")))["selection"])
        llm = self.kuro.agent_engine._llm
        del llm.chat_completion
        from contextvars import ContextVar
        llm._usage = ContextVar("test_usage", default=None)
        llm.support_tools = True
        payloads = []
        class Stream:
            async def __aiter__(self):
                yield NS(type="response.output_text.delta", delta="測試")
                yield NS(type="response.completed", response=NS(model=astra))
            async def close(self):
                pass
        async def create(**payload):
            payloads.append(payload)
            return Stream()
        llm.client.responses = NS(create=create)
        first = await self.finish(await self.api("send", dict(actor, message="first", settingsVersion=saved["version"]), write=True))
        for history in (first["history"], ""):
            await self.finish(await self.api("send", dict(actor, history=history, message="next"), write=True))
        self.assertEqual([(p["model"],p["reasoning"]["effort"]) for p in payloads], [(astra,"max")]*3)
        self.assertEqual(first["usage"][0]["reported_model"], astra)
        self.assertEqual(llm.model, qt)
        await self.api("settingsUpdate", dict(change, settingsVersion=saved["version"], patch=dict(model=None,thinking=None)), write=True)
        base = await self.api("settingsUpdate", dict(actor, scope="global", patch=dict(model=luna,thinking="none")), write=True)
        self.assertEqual(base["effective"]["model"], luna)
        role = await self.api("settingsUpdate", dict(actor, scope="role", patch=dict(model=astra)), write=True)
        self.assertEqual(role["effective"]["thinking"], "default")
        self.assertEqual(role["sources"]["thinking"], "incompatible")
        await self.finish(await self.api("send", dict(actor, message="default"), write=True))
        self.assertNotIn("reasoning", payloads[-1])
        project = await self.project(model=qt)
        scoped = dict(actor, project=project["id"])
        self.assertEqual((await self.api("settings", scoped))["effective"]["model"], qt)

    async def test_first_model_selection_is_request_local(self):
        from open_llm_vtuber.agent_workspace import turn_models
        from open_llm_vtuber.agent.stateless_llm.reasoning import capability
        llm = self.kuro.agent_engine._llm
        llm.model = "gpt-5"
        llm.reasoning_capability = capability("openai_llm", llm.model)
        candidates = ("gpt-5", "gpt-4o", "gpt-5.2", "unknown-provider")
        self.stack.enter_context(patch.object(turn_models, "launcher", return_value=(None, candidates, ())))
        from open_llm_vtuber.agent_workspace import local_choices
        self.stack.enter_context(patch.object(local_choices, "catalog", AsyncMock(return_value=[])))
        self.stack.enter_context(patch.object(turn_models, "account_models", AsyncMock(return_value=(set(candidates), False))))
        point = dict(actor="kuro")
        old = self.kuro.history_uid
        initial = await self.api("settingsUpdate", dict(point, scope="role", patch=dict(thinking="minimal")), write=True)
        raw = dict(point, message="first", settingsVersion=initial["version"])
        for bad in ({}, {"other":"medium"}, {"model":"gpt-5.1"}, {"model":"unknown-provider"},
                    {"model":"gpt-4o"}, {"model":"gpt-5.2","thinking":"minimal"}):
            await self.api("send", dict(raw, turn=bad), write=True, status=400)
        await self.api("send", dict(raw, settingsVersion="old"), write=True, status=409)
        self.assertEqual(self.calls, [])
        turn = dict(model="gpt-5.2", thinking="high")
        r = await self.finish(await self.api("send", dict(raw, turn=turn), write=True))
        self.assertEqual([r["settings"][k] for k in turn], list(turn.values()))
        self.assertEqual(r["settings"]["sources"]["model"], "turn")
        self.assertEqual(self.kuro.history_uid, old)
        self.assertEqual(llm.model, "gpt-5")
        self.assertEqual((await self.api("settings", point))["version"], initial["version"])
        new = await self.finish(await self.api("send", dict(point, history=r["history"], message="next"), write=True))
        self.assertEqual(new["settings"]["model"], "gpt-5")
        self.assertEqual(new["settings"]["thinking"], "minimal")
        no_effort = await self.finish(await self.api("send", dict(raw, turn=dict(model="gpt-4o", thinking="default")), write=True))
        self.assertEqual(no_effort["settings"]["thinking"], "default")
        for spec in (NS(local_only=True, model=""), NS(local_only=False, model="gpt-5")):
            with patch.object(turn_models, "launcher", return_value=(spec,candidates,())):
                fixed_settings = await self.api("settings", point)
                info = fixed_settings["capabilities"]
                self.assertFalse(info["switchable"])
                self.assertEqual([m["id"] for m in info["models"]], ["gpt-5"])
                await self.api("send", dict(raw, turn=turn,settingsVersion=fixed_settings["version"]), write=True, status=400)

    async def test_same_history_qt_continuation_and_no_replay(self):
        self.delay.clear()
        p = await self.project(instructions="OMI-FIRST", tools=["omi-search"], memory="conversation")
        original = self.kuro.history_uid
        base_system = self.kuro.agent_engine._system
        request = uid()
        args = dict(actor="kuro", message="今天台積電怎麼樣？", project=p["id"])
        r = await self.api("send", args, request=request)
        await asyncio.wait_for(self.entered.wait(), 3)
        self.assertEqual((await self.api("send", args, request=request))["state"], "pending")
        await self.api("send", dict(args, message="different"), request=request, status=409)
        await self.api("send", args, write=True, status=409)
        await self.api("projectUpdate", dict(action="update", project=p["id"], revision=1,
            patch=dict(name="新版", instructions="OMI-SECOND")), write=True)
        peer = await self.project(name="engineering", instructions="CODE-ONLY", tools=["project-workspace"])
        y = await self.api("send", dict(actor="yuki", message="檢查程式", project=peer["id"]), write=True)
        self.delay.set()
        done = await self.finish(r)
        await self.finish(y)
        self.assertEqual(done["revision"], 1)
        self.assertIn("OMI 123", done["text"])
        self.assertEqual(done["tools"][0]["evidence"]["market"]["price"], 123)
        for actor, prompt, _, _ in self.calls:
            self.assertIn("OMI-FIRST" if actor == "kuro" else "CODE-ONLY", prompt)
            self.assertNotIn("OMI-SECOND", prompt)
            self.assertNotIn("CODE-ONLY" if actor == "kuro" else "OMI-FIRST", prompt)
        self.assertEqual(self.kuro.history_uid, original)
        self.assertEqual(self.host.client_connections["pet"].events, [])
        self.assertTrue(any(e.get("type") == "workspace-changed" for e in self.qt.events))
        self.assertEqual((await self.api("send", args, request=request))["text"], done["text"])
        self.kuro.mcp_client.call_tool.assert_awaited_once()
        self.assertEqual(self.kuro.agent_engine._system, base_system)
        scope = dict(client_uid="qt", conf_uid="kuro", context_id=self.kuro.qt_history_context_id)
        await self.host._route_message(self.qt, "qt", dict(scope, type="fetch-and-set-history",
            request_id=uid(), expected_history_uid=original, history_uid=r["history"], projection="timeline"))
        self.assertEqual(self.kuro.history_uid, r["history"])
        second = uid()
        native = dict(scope, type="text-input", history_uid=r["history"], request_id=second, text="續聊")
        await self.host._route_message(self.qt, "qt", native)
        await self.finish(dict(id=second, actor="kuro"))
        await self.host._route_message(self.qt, "qt", native)
        view = await self.api("get", dict(actor="kuro", history=r["history"]))
        self.assertEqual(len(view["timeline"]), 4)
        self.assertEqual([x["revision"] for x in view["receipts"]], [2, 1])
        self.assertEqual(view["receipts"][0]["source"], "qt")
        self.assertEqual(view["timeline"][-1]["request"], second)
        self.assertIn("OMI-SECOND", self.calls[-1][1])
        self.assertNotIn("OMI-FIRST", self.calls[-1][1])
        self.assertIn("測試回覆 kuro", str(self.calls[-1][2]))
        self.assertTrue(view["timeline"][-1]["message_id"])
        await self.api("get", dict(actor="yuki", history=r["history"]), status=400)

    async def test_primary_occupied_closes_only_newcomer(self):
        endpoint = next(r.endpoint for r in self.app.routes if getattr(r,"path","") == "/client-ws")
        newcomer = AsyncMock()
        before = dict(self.host.client_connections)
        with patch.object(self.host, "handle_disconnect", AsyncMock()) as disconnect:
            await endpoint(newcomer, client_role="qt-primary")
            newcomer.close.assert_awaited_once_with(code=4409, reason="primary_occupied")
            disconnect.assert_not_awaited()
        self.assertEqual(self.host.client_connections, before)

    async def test_actor_tool_usage_and_definition_stability(self):
        from open_llm_vtuber.mcpp import tool_usage
        with patch.object(tool_usage, "_rows", {}):
            actor = dict(actor="kuro")
            project = await self.project(instructions="OMI", memory="conversation")
            for mode in ("fresh", "offline"):
                self.mode = mode
                await self.finish(await self.api("send", dict(**actor, message="今天台積電怎麼樣？",
                                                            project=project["id"]), write=True))
            result = await self.api("tools", actor)
            row, = result["usage"]
            self.assertEqual(row["tool"], "omi-search::omi_ask")
            self.assertEqual((row["success"], row["failure"], row["lastError"]), (1, 1, "connection"))
            self.assertGreaterEqual(row["lastSuccess"], result["usageSince"])
            self.assertEqual((await self.api("tools", dict(actor="yuki")))["usage"], [])
            self.assertNotIn("usageSince", str(self.calls))
            name = row["tool"]
            for code, expected in (("timeout", "timeout"), ("invalid_arguments", "arguments"),
                                   ("policy_denied", "permission"), ("tool_error", "source"),
                                   ("sensitive_fixture", "unknown")):
                tool_usage.record("kuro", name, False, code)
                self.assertEqual((await self.api("tools", actor))["usage"][0]["lastError"], expected)
            self.assertNotIn("sensitive_fixture", str(await self.api("tools", actor)))

    async def test_observation_and_late_command_receipt(self):
        actor = dict(actor="yuki")
        request = uid()
        await self.api("settingsUpdate", dict(**actor, scope="device", patch=dict(action="show-pet")), request=request)
        def count():
            return self.g.store.db.execute("SELECT count(*) FROM requests").fetchone()[0]
        before = count()
        for stamp, volume in ((3, 80), (2, 60), (3, 80)):
            await self.api("deviceAck", dict(**actor, request="", state="applied",
                                           sampledAt=stamp, actual=dict(volume=volume)), write=True, qt=True)
        self.assertEqual(count(), before)
        ack = dict(**actor, request=request, state="applied", sampledAt=1, actual=dict(volume=10))
        key = uid()
        for _ in range(2):
            await self.api("deviceAck", ack, request=key, qt=True)
        result = (await self.api("settings", actor))["device"]
        self.assertEqual((result["actual"]["volume"], result["request"], result["state"]), (80, request, "applied"))
        self.assertEqual(count(), before+1)

    async def test_market_receipt_required(self):
        p = await self.project(instructions="OMI", memory="conversation")
        for mode, reason in (("offline", "沒有取得"), ("stale", "舊資料")):
            self.mode = mode
            r = await self.finish(await self.api("send", dict(actor="kuro", message="今天台積電怎麼樣？",
                                                           project=p["id"]), write=True))
            self.assertIn(reason, r["text"])
            self.assertNotIn("測試回覆", r["text"])
            self.assertTrue(r["tools"])

    async def test_owner_auth_device_and_voice(self):
        for headers in ({}, dict(self.headers, origin="http://example.invalid")):
            response = await self.http.post("/launcher/workspace", json=dict(op="ai.roles", args={}), headers=headers)
            self.assertEqual(response.status_code, 403)
        roles = await self.api("roles")
        self.assertEqual({r["id"] for r in roles["roles"]}, {"kuro", "yuki"})
        await self.api("send", dict(actor="kuro", source="qt", message="fake"), write=True, status=400)
        request = uid()
        change = dict(actor="yuki", scope="device", patch=dict(action="set-appearance", opacity=50.5, x=-10))
        first = await self.api("settingsUpdate", change, request=request)
        self.assertEqual(first["device"]["state"], "pending")
        await self.api("settingsUpdate", change, request=request)
        events = [e for e in self.qt.events if e.get("type") == "workspace-device"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["actor"], "yuki")
        ack = dict(actor="yuki", request=request, state="applied",
                   actual=dict(appearance=dict(scope="actor", agentId="yuki", opacity=50.5, x=-10)))
        await self.api("deviceAck", ack, write=True, status=403)
        await self.api("deviceAck", dict(ack, actor="kuro"), write=True, status=409, qt=True)
        await self.api("deviceAck", ack, write=True, qt=True)
        after = (await self.api("settings", dict(actor="yuki")))["device"]
        self.assertEqual(after["state"], "applied")
        self.assertEqual(after["actual"], ack["actual"])
        await self.api("deviceAck", dict(actor="kuro", request="", state="offline"), write=True, qt=True)
        offline = (await self.api("settings", dict(actor="kuro")))["device"]
        self.assertEqual(offline["state"], "offline")
        self.assertFalse(offline["online"])
        await self.api("settingsUpdate", dict(change, patch=dict(action="set-appearance", scale=900)), write=True, status=400)
        point = dict(actor="kuro", history=self.kuro.history_uid, device="desktop")
        await self.api("voice", dict(point, action="focus"), write=True, status=403)
        result = await self.api("voice", dict(point, action="pin"), write=True)
        self.assertEqual(result["pinned"]["history"], point["history"])
        self.assertIsNone((await self.api("voice", dict(device="desktop", action="unpin"), write=True))["pinned"])
        msg = dict(actor="kuro", history=self.kuro.history_uid, message="fixture", project="")
        await self.finish(await self.api("send", msg, write=True))
        records = await self.api("get", dict(actor="kuro", history=self.kuro.history_uid))
        command = dict(point, action="play", message_id=records["timeline"][0]["message_id"])
        await self.api("voice", command, write=True, status=409)
        command["message_id"] = records["timeline"][1]["message_id"]
        await self.api("voice", dict(command, text="forged"), write=True, status=403)
        result = await self.api("voice", command, write=True)
        self.assertEqual(result["receipt"]["source"], "web")
        self.assertEqual(result["receipt"]["message_id"], command["message_id"])
        await asyncio.sleep(.02)
        self.assertEqual(len(self.calls), 1)

    async def test_project_binding_settings_recovery(self):
        project = await self.project(name="新建", instructions="工程初版", style="project", memory="conversation")
        key = project["id"]
        self.assertEqual(project["path"], "")
        history = self.kuro.history_uid
        target = dict(actor="kuro", history=history)
        await self.api("projectUpdate", dict(target, action="bind", project=key), write=True)
        await self.api("projectUpdate", dict(action="delete", project=key, revision=1), write=True, status=400)
        await self.api("projectUpdate", dict(action="update", project=key, revision=7, patch=dict(name="bad")),
                       write=True, status=409)
        for scope in ("global", "role", "conversation"):
            result = await self.api("settingsUpdate", dict(target, scope=scope, patch=dict(style=scope)), write=True)
        self.assertEqual(result["effective"]["style"], "conversation")
        self.assertEqual(result["sources"]["style"], "conversation")
        reply = await self.api("settingsUpdate", dict(target, scope="conversation", patch=dict(style=None)), write=True)
        self.assertEqual(reply["effective"]["style"], "project")
        self.assertEqual((await self.api("settings", dict(actor="yuki")))["effective"]["style"], "global")
        request = uid()
        args = dict(target, message="我的測試內容")
        r = await self.finish(await self.api("send", args, request=request))
        self.assertEqual(r["settings"]["style"], "project")
        self.assertEqual(r["project"], key)
        self.assertIn("工程初版", self.calls[0][1])
        self.assertEqual((await self.api("history", dict(actor="kuro", q="測試內容")))["histories"][0]["project"], key)
        self.assertEqual((await self.api("tasks", dict(actor="kuro")))["tasks"][0]["request"], request)
        self.assertEqual((await self.api("memories", target))["memories"], [])
        self.g.store.db.close()
        self.g.store = Receipts(self.root / "work.workspace.sqlite3")
        self.assertEqual((await self.api("send", args, request=request))["state"], "finished")
        self.assertEqual(len(self.calls), 1)
        await self.api("projectUpdate", dict(target, action="bind", project=""), write=True)
        await self.api("projectUpdate", dict(action="delete", project=key, revision=1), write=True)
        self.assertEqual((await self.api("projects"))["projects"], [])
        self.assertEqual(len((await self.api("get", target))["timeline"]), 2)

    async def test_disconnect_and_stop_are_distinct(self):
        self.delay.clear()
        args = dict(actor="yuki", message="工作")
        r = await self.api("send", args, write=True)
        await asyncio.wait_for(self.entered.wait(), 3)
        await self.host.handle_disconnect("peer")
        self.assertFalse(self.g.active["yuki"][0].cancelled())
        self.delay.set()
        done = await self.finish(r)
        self.assertEqual(done["text"], "測試回覆 yuki")
        self.assertEqual((await self.api("send", args, request=r["id"]))["state"], "finished")
        self.delay.clear()
        self.entered.clear()
        r = await self.api("send", dict(args, actor="kuro"), write=True)
        await asyncio.wait_for(self.entered.wait(), 3)
        await self.api("voice", dict(device="desktop", action="stop", request=r["id"]), write=True)
        self.assertIn("kuro", self.g.active)
        stopped = await self.api("stop", dict(actor="kuro", request=r["id"]), write=True)
        self.assertEqual(stopped["state"], "cancelled")
        self.assertEqual(len(self.calls), 2)

    async def test_refresh_scoped_and_next_turn_uses_new_schema(self):
        from mcp.types import Tool, ToolAnnotations
        from open_llm_vtuber.mcpp.mcp_client import MCPClient
        from open_llm_vtuber.mcpp.server_registry import ServerRegistry
        ctx = self.kuro
        registry = object.__new__(ServerRegistry)
        registry.servers = ctx.mcp_server_registery.servers
        ctx.tool_manager.adapter.server_registery = registry
        version = 1
        async def discover(client, name):
            tool = Tool(name="omi_ask" if name == "omi-search" else "read_fixture",
                description="fixture", annotations=ToolAnnotations(readOnlyHint=True),
                inputSchema=dict(type="object", properties=dict(question=dict(type="string", description=f"v{version}"))))
            return DiscoveryResult(name, tools=[tool], complete=True, observed_at="fixture", peer_version=str(version))
        with patch.object(MCPClient, "discover_tools", discover):
            for name in ("project-workspace", "japanese-study", "omi-search"):
                result = await self.api("toolRefresh", dict(actor="kuro", server=name, reconnect=True), write=True)
                self.assertTrue(result["confirmed"])
            version = 2
            update = await self.api("toolRefresh", dict(actor="kuro", server="omi-search"), write=True)
            self.assertEqual(update["changed"], ["omi-search::omi_ask"])
            rows = {s["id"]: s for s in update["servers"]}
            self.assertEqual(rows["japanese-study"]["version"], "1")
            self.assertIsNone(rows["extra"]["connected"])
            self.assertEqual(rows["omi-search"]["version"], "2")
            self.assertEqual(ctx.mcp_client.retire.await_count, 3)
            project = await self.project(tools=["omi-search"])
            result = await self.finish(await self.api("send", dict(actor="kuro", project=project["id"],
                                                                 message="今天台積電怎麼樣？"), write=True))
            self.assertEqual(result["tools"][0]["state"], "completed")
            self.assertIn("v2", str(self.calls[0][-1]))
            self.assertNotIn("read_fixture", str(self.calls[0][-1]))
            self.assertNotIn("lastSuccess", str(self.calls[0][-1]))
            current = await self.api("tools", dict(actor="kuro"))
            tool, = next(s for s in current["servers"] if s["id"] == "omi-search")["tools"]
            self.assertGreater(tool["usage"]["success"], 0)
            with patch.object(ctx.tool_manager, "refresh", wraps=ctx.tool_manager.refresh) as refresh:
                from open_llm_vtuber.mcpp import tool_usage
                original = refresh._mock_wraps
                async def change_usage(names):
                    tool_usage.record("kuro", tool["name"], False, "timeout")
                    return await original(names)
                refresh.side_effect = change_usage
                again = await self.api("toolRefresh", dict(actor="kuro", server="omi-search"), write=True)
                self.assertEqual(again["changed"], [])
                updated, = next(s for s in again["servers"] if s["id"] == "omi-search")["tools"]
                self.assertEqual(updated["usage"]["lastError"], "timeout")
            ctx.tool_manager.invalidate("omi-search")
            ctx.tool_manager.invalidate("japanese-study")
            version = 3
            await self.finish(await self.api("send", dict(actor="kuro", history=result["history"],
                message="今天台積電怎麼樣？"), write=True))
            self.assertIn("v3", str(self.calls[-1][-1]))
            self.assertIn("japanese-study", ctx.tool_manager._dirty)

    @staticmethod
    def compact():
        return {"status": {"readiness": {"answer_ready": False, "missing": ["intraday"]}},
                "evidence": {"data": {
                    "technical": {"structure": {"as_of": "2026-12-14", "last_price": 999}},
                    "quote": {"snapshot": {"last_price": 123, "last_trade_time": "2026-12-15T13:30:00+08:00",
                                           "quote_time": "2026-12-15T13:30:00+08:00"}},
                    "data": {"freshness": {"as_of": "2026-12-15T13:30:00+08:00"}}}}}

    def test_compact_omi_quote_is_one_snapshot(self):
        from open_llm_vtuber.agent_workspace.market import snapshot, qualification
        data = self.compact()
        quote = snapshot(data, dict(symbol="2330"))
        report = qualification(quote)
        for word in ("2330", "123", "13:30", "非即時", "尚未就緒", "intraday"):
            self.assertIn(word, report)
        self.assertNotIn("999", report)
        self.assertNotIn("12-14", report)
        self.assertFalse(snapshot(dict(data, targets=["2330", "2303"]), dict(symbol="2330")))
        row = data["evidence"]["data"]["quote"]["snapshot"]
        row["last_trade_time"] = "13:30"
        self.assertIn("13:30:00+08:00", qualification(snapshot(data, dict(symbol="2330"))))
        row["symbol"] = "2303"
        self.assertFalse(snapshot(data, dict(symbol="2330")))
        del row["last_trade_time"], row["quote_time"]
        self.assertIn("缺少可核對的報價時間", qualification(snapshot(data)))


    @staticmethod
    def owner_envelope():
        stamp = "2026-12-15T13:30:00+08:00"
        target = dict(type="tw_stock", market="TW", id="2330")
        return dict(contract_version="omi.decision.v4", target=target, status=dict(readiness=dict(
            answer_ready=False, facts_ready=True, analysis_ready=True, blocked_sections=["decision"])),
            projection=dict(truncated=True, omitted_capabilities=["news.events"]),
            evidence=dict(data={"target.identity": dict(target), "technical.structure": dict(
                as_of="2026-12-14", price=999), "data.freshness": dict(as_of=stamp),
                "quote.snapshot": dict(kind="quote_snapshot", status="stale", last_price=123, price=123,
                    last_trade_price=123, last_trade_time=stamp, quote_time=stamp, currency="TWD",
                    session_phase="post_close_snapshot", selected_provider="twse_mis")},
                capability_status={"quote.snapshot": dict(facts_usable=True, freshness_status="stale")}))

    def test_omi_v4_projection_and_unabridged_text_fallback(self):
        from open_llm_vtuber.agent_workspace.market import from_result, qualification, snapshot
        args = dict(symbol="2330", market="tw", realtime_policy="cache_only")
        data = dict(padding="x"*140000, **self.owner_envelope())
        raw = json.dumps(data)
        block = dict(type="text", text=raw)
        value = ToolResult(content_items=[block])
        self.assertIn("[truncated;", value.model_text())
        expected = snapshot(data, args)
        self.assertEqual(expected["source"], 'evidence.data["quote.snapshot"]')
        for result in (value, ToolResult(structured_content={"result":raw}), ToolResult(structured_content=data)):
            self.assertEqual(from_result(result, args, ()), expected)
        self.assertFalse(from_result(ToolResult(content_items=[block, block]), args, ()))
        self.assertFalse(snapshot(data, dict(args, market="us")))
        body = data["evidence"]["data"]
        body["target.identity"]["id"] = "2303"
        self.assertFalse(snapshot(data, args))
        body["target.identity"]["id"] = "2330"
        body["quote"] = {"snapshot":dict(price=999)}
        self.assertFalse(snapshot(data, args))
        del body["quote"]
        quote = body["quote.snapshot"]
        del quote["last_price"], quote["price"], quote["quote_time"]
        self.assertIn("最後成交價 123", qualification(snapshot(data, args)))
        quote["last_trade_available"] = False
        self.assertNotIn("123", qualification(snapshot(data, args)))
        del quote["last_trade_available"], quote["last_trade_time"]
        self.assertIn("缺少可核對的報價時間", qualification(snapshot(data, args)))
        del body["quote.snapshot"]
        self.assertFalse(snapshot(data, args))

    async def test_compact_quote_through_executor_and_history(self):
        self.mode = "compact"
        ctx = self.kuro
        adapter = ctx.tool_manager.adapter
        name = "omi-search::omi_read_stock_context"
        wire = FormattedTool(dict(type="object", properties={key: dict(type="string") for key in
            ("symbol", "market", "payload_level", "realtime_policy")}), "omi-search",
            read_only=True, canonical_id=name, wire_name="omi_read_stock_context")
        catalog = {name: wire}
        manager = ToolManager(*adapter.format_tools_for_api(catalog), catalog)
        manager.bind_discovery(adapter, ["omi-search"])
        ctx.agent_engine._tool_manager = ctx.tool_manager = manager
        ctx.agent_engine._tool_executor = ctx.tool_executor = ToolExecutor(ctx.mcp_client, manager, actor="kuro")
        project = await self.project(tools=[name], instructions="OMI quote", memory="conversation")
        msg = dict(actor="kuro", project=project["id"], message="今天台積電怎麼樣？")
        turn = await self.finish(await self.api("send", msg, write=True))
        result = await self.api("get", dict(actor="kuro", history=turn["history"]))
        self.assertEqual(result["timeline"][-1]["content"], turn["text"])
        self.assertEqual(turn["tools"][0]["name"], name)
        self.assertTrue(turn["tools"][0]["evidence"]["market"]["cache_only"])
        for value in ("2330", "最後成交價 123 TWD", "13:30", "非即時", "盤後快照", "decision", "news.events"):
            self.assertIn(value, turn["text"])
        self.assertNotIn("測試回覆", turn["text"])
        self.assertNotIn("999", turn["text"])

    async def test_project_after_memory_budget_and_settings_override(self):
        history = self.kuro.history_uid
        point = dict(actor="kuro", history=history)
        for i in range(12):
            chat_history_manager.store_message("kuro", history, "ai" if i % 2 else "human", f"prior-{i:02}")
        project = await self.project(instructions="RETAIN-INSTRUCTIONS", memory="conversation", style="PROJECT")
        await self.api("projectUpdate", dict(point, action="bind", project=project["id"]), write=True)
        for layer in ("global", "role", "conversation"):
            await self.api("settingsUpdate", dict(point, scope=layer, patch=dict(style=layer.upper())), write=True)
        turn = await self.finish(await self.api("send", dict(point, message="newer"), write=True))
        self.assertEqual(turn["settings"]["sources"]["style"], "conversation")
        _, prompt, messages, _ = self.calls[-1]
        self.assertIn("RETAIN-INSTRUCTIONS", prompt)
        self.assertIn("CONVERSATION", prompt)
        self.assertNotIn("prior-00", str(messages))
        self.assertIn("prior-11", str(messages))
        self.assertEqual((await self.api("get", point))["timeline"][0]["content"], "prior-00")
        await self.api("settingsUpdate", dict(point, scope="conversation", patch=dict(style=None)), write=True)
        self.assertEqual((await self.api("settings", point))["effective"]["style"], "PROJECT")

    async def test_dynamic_project_does_not_require_profile_restart(self):
        from kuro_launcher.runtime_revision import inventory
        root = self.root
        # Sort the new workspace before this definition to exercise role defaults.
        legacy = root / "projects" / "zz-base"
        legacy.mkdir(parents=True)
        (legacy / "system.md").write_text("initial", encoding="utf8")
        (legacy / "project.yaml").write_text("project_id: base\nprompts: {project_prompt: system.md, "
                                            "tool_prompt: system.md}\n", encoding="utf8")
        settings = root / "kuro_launcher.settings.yaml"
        settings.write_text("startup_profile: {}\n", encoding="utf8")
        roles = root / "Open-LLM-VTuber" / "characters"
        roles.mkdir(parents=True, exist_ok=True)
        role = roles / "role.yaml"
        role.write_text("character_config: {default_project_id: base}", encoding="utf8")
        before = inventory(root)
        self.assertIsNotNone(before["profiles"])
        hot = inventory(root, ("pronunciation",))
        draft = await self.project(name="dynamic", instructions="one")
        key = draft["id"]
        self.assertEqual(before, inventory(root))
        change = dict(action="update", project=key, revision=1, patch=dict(instructions="two"))
        await self.api("projectUpdate", change, write=True)
        self.assertEqual(before, inventory(root))
        self.assertEqual(self.g.projects.read(key)["instructions"], "two")
        definition = self.g.projects.definitions()[key]
        (definition.path.parent / "tts_pronunciation.json").write_text("[]", encoding="utf8")
        self.assertNotEqual(inventory(root, ("pronunciation",)), hot)
        self.assertEqual(before, inventory(root))
        await self.api("projectUpdate", dict(action="delete", project=key, revision=2), write=True)
        self.assertEqual(before, inventory(root))
        (legacy / "system.md").write_text("boot change", encoding="utf8")
        self.assertNotEqual(before["profiles"], inventory(root)["profiles"])

    async def test_startup_project_inputs_still_detect_edits(self):
        from kuro_launcher.runtime_revision import inventory
        roles = self.root / "Open-LLM-VTuber" / "characters"
        roles.mkdir(parents=True, exist_ok=True)
        role = roles / "role.yaml"
        settings = self.root / "kuro_launcher.settings.yaml"
        settings.write_text("startup_profile: {project: byName}\n", encoding="utf8")
        selected = await self.project(name="byName")
        default = await self.project(name="other")
        role.write_text("character_config: {default_project_id: " + default["id"] + "}", encoding="utf8")
        def profiles():
            value = inventory(self.root, ("profiles",))["profiles"]
            self.assertIsNotNone(value)
            return value
        before = profiles()
        for item in (selected, default):
            definition = self.g.projects.definitions()[item["id"]]
            for path in (definition.project_prompt_path, definition.tool_prompt_path,
                         definition.response_style_prompt_path, definition.path):
                path.write_text(path.read_text(encoding="utf8") + "\n# change", encoding="utf8")
                updated = profiles()
                self.assertNotEqual(before, updated)
                before = updated
        role.write_text("character_config: {default_project_id: base}", encoding="utf8")
        self.assertNotEqual(before, profiles())

    async def test_upgrade_and_missing_definition_preserve_history(self):
        from kuro_launcher.history_projects import history_projects
        history = self.yuki.history_uid
        folder = history_projects(self.root, "yuki", dict(action="create", revision=0, name="舊分類"))
        history_projects(self.root, "yuki", dict(action="move", revision=1, historyUid=history, folderId=folder["folderId"]))
        old = (await self.api("projects"))["folders"]
        self.assertEqual(old[0]["histories"], [history])
        upgrade = dict(action="upgrade", actor="yuki", revision=2, folderId=folder["folderId"])
        created = await self.api("projectUpdate", upgrade, write=True)
        key = created["project"]["id"]
        self.assertEqual((await self.api("projects"))["folders"], old)
        self.assertEqual((await self.api("get", dict(actor="yuki", history=history)))["project"], key)
        self.g.projects.definitions()[key].project_prompt_path.rename(self.root / "hidden.md")
        failed = await self.api("send", dict(actor="yuki", history=history, message="test"), write=True, status=422)
        self.assertEqual(failed["error"], "PROJECT_UNAVAILABLE")
        self.assertFalse(self.calls)
        self.assertEqual((await self.api("get", dict(actor="yuki", history=history)))["timeline"], [])

    async def test_agenda_and_workspace_notifications(self):
        with patch("open_llm_vtuber.mcpp.schedule_transport.request", return_value=dict(
            contract="kuro.core.agenda.v1", coverage="partial", items=[
                dict(id="local", occurrence="2026-12-15", title="fixture", state="overdue", account="omit")])):
            result = await self.api("tasks")
            self.assertEqual(result["schedule"]["coverage"], "partial")
            detail = await self.api("tasks", dict(job=result["tasks"][0]["id"]))
            self.assertNotIn("account", detail["detail"])
        db = self.desktop.workspace.journal
        job = uuid4().hex
        db.execute(dict(operation=job, action="create", topic="fixture", mode="discuss", actors=["kuro"]),
                   {"kuro"}, {"kuro":"fixture"})
        with db.write():
            db.db.execute("UPDATE jobs SET state='completed',unread=1 WHERE id=?", (job,))
            db.log(job, "completed")
        self.desktop.workspace.changed.add(job)
        await self.desktop.workspace.publish()
        result = await self.api("voice", dict(action="status"))
        event = result["notifications"][0]
        self.assertEqual(event["task"], job)
        mark = dict(action="read", task=job, version=event["version"], device="desktop")
        invalid = [(dict(mark, device="other"), 400), (dict(mark, device=None), 400),
                   ({k: v for k, v in mark.items() if k != "device"}, 400),
                   (dict(mark, version=0), 409), (dict(mark, version=True), 400),
                   (dict(mark, text="forged"), 403), (dict(mark, owner=True), 400),
                   (dict(mark, actor="yuki"), 409), (dict(mark, malformed=True), 400)]
        with patch.object(db, "execute", wraps=db.execute) as change:
            for args, status in invalid:
                with self.subTest(args=args):
                    await self.api("voice", args, write=True, status=status)
                    self.assertTrue(db.job(job)["unread"])
                    self.assertEqual((await self.api("voice"))["notifications"], [event])
            change.assert_not_called()
            request = uid()
            for _ in range(2):
                self.assertEqual((await self.api("voice", mark, request=request))["notifications"], [])
            change.assert_called_once()
        self.assertFalse(db.job(job)["unread"])

    async def test_unknown_after_process_loss_never_reexecutes(self):
        from open_llm_vtuber.agent_workspace.receipts import digest
        request = uid()
        actor = "kuro"
        history = self.kuro.history_uid
        args = dict(actor=actor, history=history, message="lost")
        self.g.store.claim(request, digest([False, "ai.send", args, {}]), "ai.send", actor, history)
        self.g.store.save(request, dict(id=request, request=request, state="pending", progress="tool",
            turn=uuid4().hex, actor=actor, history=history, text=""), "pending")
        self.g.store.db.close()
        self.g.store = Receipts(self.root / "work.workspace.sqlite3")
        for _ in range(2):
            read = await self.api("receipt", dict(actor=actor, request=request))
            self.assertEqual((read["id"], read["state"]), (request, "unknown"))
            self.assertFalse(self.calls)
        replay = await self.api("send", args, request=request)
        self.assertEqual(replay["state"], "unknown")
        self.assertEqual(replay["error"], "RUNTIME_INTERRUPTED")
        self.assertEqual(self.calls, [])

    async def test_real_loopback_gateway_and_qt_adapter(self):
        import socket
        import subprocess
        import shutil
        import uvicorn
        from kuro_launcher.qt_workspace import workspace_call, device_ack
        from kuro_launcher.qt_workspace_device import apply_device
        projects = Path(__file__).resolve().parents[2]
        entry = projects / "lululab-site/gateway/desktop.mjs"
        if not entry.exists():
            entry = projects / "lululab-site-public-export-current/gateway/desktop.mjs"
        node = shutil.which("node")
        if not node or not entry.exists():
            self.skipTest("requires the sibling LuluLab gateway and Node")
        # Never point at a running Kuro. Substitute only the ephemeral listener port.
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(self.app, log_config=None, lifespan="off", access_log=False))
            serve = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                for _ in range(200):
                    if server.started:
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(server.started)
                identity = dict(agentId="yuki", presentationInstance="synthetic", instanceId="window")
                appearance = dict(identity, scope="actor", opacity=100, scale=100, alwaysOnTop=False, x=0, y=0)
                sent = []

                def command(action, args):
                    sent.append((action, args))
                    appearance.update({k: args[k] for k in ("opacity", "scale", "alwaysOnTop", "x", "y")})
                    return {"ok": True}

                controller = NS(cfg=NS(llm_port=port), desktop_agents={"yuki": NS(headless=False)},
                    appearance=lambda actor: dict(outfits=[], expressions=[]), run_pet_command=command,
                    _read_pet_shell_status=lambda actor, timeout: dict(identity, appearance=dict(appearance)))

                async def dispatch(raw):
                    event = json.loads(raw)
                    self.qt.events.append(event)
                    if event["type"] == "workspace-device":
                        actor = event["actor"]
                        result = apply_device(controller, actor, event["desired"])
                        ack = await asyncio.to_thread(device_ack, controller, actor, event["request"], result)
                        self.assertTrue(ack["ok"], ack)

                self.qt.send_text = dispatch
                script = """
                    const {desktop}=await import(process.argv[1]);
                    const call=(op,args,id)=>desktop({op,args,...(id?{id,confirm:true}:{})},
                        (url,options)=>fetch(url.replace(':23456', ':'+process.argv[2]), options));
                    const {roles}=await call('ai.roles',{});
                    if(!roles.find(r=>r.id==='yuki')) throw Error('MISSING');
                    const id=crypto.randomUUID(), args={actor:'yuki',message:'hello'};
                    const first=await call('ai.send',args,id);
                    const again=await call('ai.send',args,id);
                    if(first.history!==again.history) throw Error('DUPLICATE');
                    const target={actor:'yuki',history:first.history};
                    for(let i=0;i<100;i++) {
                        const receipt=await call('ai.receipt',{actor:'yuki',request:id});
                        if(receipt.state==='finished') break;
                        await new Promise(r=>setTimeout(r,25));
                    }
                    const {timeline}=await call('ai.get',target);
                    const patch={action:'set-appearance',opacity:60.5,scale:125,x:-10,y:20,alwaysOnTop:true};
                    const intent=crypto.randomUUID();
                    for(let i=0;i<2;i++) await call('ai.settingsUpdate',{actor:'yuki',scope:'device',patch},intent);
                    const {device}=await call('ai.settings',{actor:'yuki'});
                    if(device.request!==intent || device.state!=='applied' || device.actual.appearance.x!==-10)
                        throw Error('READBACK');
                    const prefs=await call('ai.voice',{action:'settings',device:'desktop',mode:'study'},crypto.randomUUID());
                    if(prefs.mode!=='study' || prefs.remote) throw Error('VOICE');
                    console.log(JSON.stringify({history:first.history,id,device,answer:timeline.at(-1)?.content}));
                """
                env = {k: os.environ[k] for k in ("SystemRoot", "LOCALAPPDATA", "PATH", "SystemDrive",
                       "ProgramData", "TEMP", "TMP", "TMPDIR", "PROJECT_TEST_TEMP") if k in os.environ}
                result = await asyncio.to_thread(subprocess.run, [node, "--input-type=module", "-e", script,
                    entry.as_uri(), str(port)], capture_output=True, timeout=15, env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="ignore"))
                ticket = json.loads(result.stdout)
                await self.finish(dict(actor="yuki", id=ticket["id"]))
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0][1]["expectedPresentation"], "synthetic")
                self.assertEqual(sent[0][1]["expectedInstanceId"], "window")
                self.assertEqual(ticket["device"]["actual"]["appearance"], appearance)
                prefs = await asyncio.to_thread(workspace_call, controller, dict(op="voice",
                    args=dict(action="status", device="desktop")))
                self.assertEqual(prefs["data"]["mode"], "study")
                view = await asyncio.to_thread(workspace_call, controller,
                    dict(op="get", args=dict(actor="yuki", history=ticket["history"])))
                self.assertTrue(view["ok"], view)
                self.assertEqual(view["data"]["timeline"][-1]["request"], ticket["id"])
                self.assertEqual(view["data"]["timeline"][-1]["content"], ticket["answer"])
                self.assertEqual(ticket["answer"], "測試回覆 yuki")
                self.assertEqual(len(self.calls), 1)
            finally:
                server.should_exit = True
                await serve
