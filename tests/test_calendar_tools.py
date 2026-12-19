"""Real stdio discovery and Core HTTP, with a controlled review decision and lost reply."""

import json, asyncio, os, sys, unittest, uuid
from pathlib import Path
from unittest.mock import patch
from calendar_fixture import Fixture, create
from kuro_launcher.services import llm_core_environment

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "Open-LLM-VTuber"
sys.path.insert(0, str(APP / "src"))
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.tool_result import ToolResult


class Review:
    receipts = {}
    decision = "approved"

    def identity(self):
        return "fixture"

    async def request(self, *args):
        return uuid.uuid4().hex, self.decision


class Tools(Fixture, unittest.TestCase):
    def test_chain(self):
        env = dict(KURO_CORE_URL=self.url, KURO_CORE_TOKEN="s" * 40, KURO_CORE_INSTANCE="test")
        child = dict.fromkeys(env, "old")
        llm_core_environment(child, {})
        self.assertEqual(child, {})
        llm_core_environment(child, env)
        self.assertEqual(child, env)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(APP)
        with patch.dict(os.environ, child):
            asyncio.run(self.chain())

    async def chain(self):
        # Limit discovery to this test's Core. A clean checkout has no personal registry.
        config = self.path.parent / "calendar-mcp.json"
        config.write_text(json.dumps({"mcp_servers": {"kuro-schedule": {"transport": "core_stdio"}}}),
                          encoding="utf8")
        reg = ServerRegistry(config)
        adapter = ToolAdapter(reg)
        _, o, c = await adapter.get_tools(["kuro-schedule"])
        manager = ToolManager(o, c, adapter.get_last_formatted_tools_dict())
        manager.bind_discovery(adapter, ["kuro-schedule"])
        client = MCPClient(reg)
        executor = ToolExecutor(client, manager)
        decision = Review()
        executor.reviews = decision
        if os.getenv("KURO_TEST_NATIVE_REVIEW") == "1":
            from types import SimpleNamespace
            from PySide6.QtWidgets import QApplication, QMessageBox
            from PySide6.QtCore import QTimer
            from kuro_launcher.qt_web_host import confirm_tool_operation
            from kuro_launcher.tool_review import ToolReviews, VERIFY_ENV, decide, launcher_verifier

            app = QApplication.instance() or QApplication([])
            verifier = launcher_verifier()
            os.environ[VERIFY_ENV] = verifier  # outer patch.dict restores the isolated environment
            scope = dict(client_uid="test", context_id="test", conf_uid="test", history_uid="test")

            def confirm(method, review):
                self.assertIn(
                    review["tool"],
                    (
                        "kuro-schedule::google_write",
                        "kuro-schedule::local_schedule_write",
                        "kuro-schedule::calendar_withdraw",
                    ),
                )
                button = (
                    QMessageBox.StandardButton.Yes
                    if decision.decision == "approved"
                    else QMessageBox.StandardButton.No
                )
                QTimer.singleShot(0, lambda: app.activeModalWidget().button(button).click())
                return confirm_tool_operation(None, review)

            async def send(raw):
                chat = SimpleNamespace(
                    _conversation_identity=lambda: scope, _send_json=executor.reviews.resolve
                )
                decide(chat, json.loads(raw), confirm)

            executor.reviews = ToolReviews.paired(None, verifier, lambda: scope, send)
            self.assertTrue(executor.inventory()["confirmation_available"])
        for text, tool in [("明天有哪些行程", "schedule_list"), ("把測試行程改到下午", "google_write")]:
            names = manager.get_formatted_tools("OpenAI", text)
            self.assertIn(tool, str(names))

        from open_llm_vtuber.mcpp.turn_scope import turn_scope

        async def call(name, args, text="", offer=None):
            name = "kuro-schedule::" + name
            async with executor.turn_session():
                sel = ToolSelection(manager, "OpenAI", scope=turn_scope(text))
                sel.web_calendar_offer = offer
                await sel.discover({"load": [name]}, executor._tool_policy)
                sel.descriptors()
                self.assertIn(name, sel.names)
                rows = [
                    x
                    async for x in executor.execute_tools(
                        [dict(id=uuid.uuid4().hex, name=name, input=args)], "OpenAI", sel
                    )
                ]
                self.model = rows[-1]["results"][0]["content"]
                return rows[-2]

        from open_llm_vtuber.agent_workspace.store import Journal
        from open_llm_vtuber.mcpp.operation_journal import OperationJournal

        previous = None

        def reconnect():
            nonlocal previous, executor
            if previous:
                previous.close()
            previous = Journal(self.path.parent / "agent-work.sqlite3")
            self.addCleanup(previous.close)
            connection = ToolExecutor(client, manager)
            connection.reviews = executor.reviews
            connection.bind_operations(OperationJournal(previous), "test")
            executor = connection

        reconnect()
        original = client.call_tool

        async def drop(*args, **kw):
            result = await original(*args, **kw)
            self.assertFalse(result.is_error, result.reason_code)
            return ToolResult(
                status="unknown", is_error=True, result_received=False, reason_code="result_unknown"
            )

        status = await call("schedule_status", {})
        self.assertIn("unconnected", status["content"])
        draft = create(summary="resume me")
        draft.pop("account")
        draft.pop("calendarId")
        await call("google_write", draft)
        pending = json.JSONDecoder().raw_decode(self.model)[0]
        self.assertFalse(pending["applied"])
        self.assertEqual(pending["calendar"]["state"], "draft")
        await call("schedule_status", {})
        saved = json.JSONDecoder().raw_decode(self.model)[0]["calendar"]["operations"][0]
        self.assertEqual(saved["operationId"], draft["operationId"])
        port = self.server.port
        self.server.stop()
        self.assertIn("core_unavailable", (await call("schedule_status", {}))["content"])
        self.boot(port)
        self.connect()
        g = create()
        g.pop("account")
        g.pop("calendarId")
        decision.decision = "cancelled"
        await call("google_write", g)
        self.assertFalse(self.writes)
        decision.decision = "approved"
        with patch.object(client, "call_tool", drop):
            await call("google_write", g)
        self.assertEqual(len(self.writes), 1)
        reconnect()
        self.assertEqual(len(executor.operations.pending("test")), 1)
        fresh = dict(
            g, operationId=str(uuid.uuid4()), scope="event", eventId=None, etag=None, originalStartTime=None
        )
        self.assertEqual((await call("google_write", fresh))["outcome"], "result_unknown")
        self.assertEqual(len(self.writes), 1)
        await call("calendar_receipt", dict(operationId=str(uuid.uuid4())))
        self.assertTrue(executor._uncertain_writes)
        await call("calendar_receipt", dict(operationId=g["operationId"]))
        self.assertFalse(executor._uncertain_writes)
        await call("google_write", g)
        self.assertEqual(len(self.writes), 1)
        await call("google_write", fresh)
        self.assertEqual(len(self.writes), 2)
        local = dict(
            action="create",
            idempotencyKey="stable",
            item=dict(title="local", kind="deadline", allDay=True, due="2026-12-12", timezone="UTC"),
        )
        with patch.object(client, "call_tool", drop):
            await call("local_schedule_write", local)
        reconnect()
        self.assertEqual(len(executor.operations.pending("test")), 1)
        new = dict(
            local, idempotencyKey="new", id=None, scope=None, expectedRevision=None, occurrenceDate=None
        )
        self.assertEqual((await call("local_schedule_write", new))["outcome"], "result_unknown")
        await call("local_schedule_write", dict(new, idempotencyKey="stable"))
        self.assertFalse(executor._uncertain_writes)
        self.assertEqual(len(self.view()["items"]), 3)
        await call("local_schedule_write", new)
        self.assertEqual(len(self.view()["items"]), 4)
        listing = await call("schedule_list", dict(start="2026-12-09", end="2026-12-15", timezone="UTC"))
        self.assertEqual(listing["outcome"], "reply_received")
        self.assertIn("local", client.last_call_result.model_text())
        self.assertEqual(len(client.last_call_result.structured_content["items"]), 4)

        self.assertIn("local", self.model)
        remote = self.events[self.primary]
        remote["instance"] = dict(
            id="instance",
            etag="etag-instance",
            summary="moved",
            recurringEventId="master",
            originalStartTime={"date": "2026-12-01"},
            start={"date": "2026-12-12"},
            end={"date": "2026-12-13"},
        )
        self.cmd(action="sync")
        await call("schedule_list", dict(start="2026-12-09", end="2026-12-15", timezone="UTC"))
        data = json.JSONDecoder().raw_decode(self.model)[0]
        g = next(row["item"]["google"] for row in data["items"] if row["item"]["title"] == "moved")
        self.assertEqual(
            (g["seriesId"], g["start"], g["originalStartTime"]),
            ("master", {"date": "2026-12-12"}, {"date": "2026-12-01"}),
        )
        target = {k: g[k] for k in ("account", "calendarId", "eventId")}
        await call("google_event", target)
        event = json.JSONDecoder().raw_decode(self.model)[0]["calendar"]
        self.assertEqual(event["etag"], g["etag"])
        await call(
            "google_write",
            dict(
                **target,
                operationId=str(uuid.uuid4()),
                action="update",
                scope="instance",
                etag=event["etag"],
                originalStartTime=event["originalStartTime"],
                changes={"summary": "changed"},
            ),
        )
        self.assertTrue(json.JSONDecoder().raw_decode(self.model)[0]["calendar"]["applied"])
        self.assertEqual(remote["instance"]["summary"], "changed")

        # Here the real HTTP transport loses the response, and the readback
        # endpoint is temporarily offline. Keep the same ID through recovery.
        body = create(summary="lost reply")
        self.drop = self.unreadable = True
        outcome = await call("google_write", body)
        self.assertEqual(outcome["outcome"], "result_unknown")
        count = len(self.writes)
        self.drop = self.unreadable = False
        await call("google_write", dict(body, scope="event", eventId=None))
        self.assertEqual(len(self.writes), count)
        self.assertFalse(executor._uncertain_writes)
        self.assertTrue(json.JSONDecoder().raw_decode(self.model)[0]["calendar"]["applied"])
        self.reject = 429
        resume = dict(
            action="create",
            operationId=str(uuid.uuid4()),
            draftId=saved["operationId"],
            changes=saved["changes"],
        )
        await call("google_write", resume)
        pending = json.JSONDecoder().raw_decode(self.model)[0]
        self.assertEqual((pending["calendar"]["state"], pending["applied"]), ("retryable", False))
        self.assertIn("未套用", pending["notice"])
        self.assertEqual(self.cal.record(saved["operationId"])["replacement"], resume["operationId"])
        self.assertIn(resume["operationId"], self.cal.status()["unresolved"])
        self.reject = 0
        self.cal.sync(recover=True)
        await call("calendar_receipt", dict(operationId=resume["operationId"]))
        self.assertTrue(json.JSONDecoder().raw_decode(self.model)[0]["calendar"]["applied"])
        self.assertEqual(sum(e.get("summary") == "resume me" for e in self.events[self.primary].values()), 1)
        self.offline = True
        pending = create(summary="withdraw me")
        await call("google_write", pending)
        self.assertEqual(json.JSONDecoder().raw_decode(self.model)[0]["calendar"]["state"], "queued")
        decision.decision = "cancelled"
        key = dict(operationId=pending["operationId"])
        before = self.provider_calls
        await call("calendar_withdraw", key, "不要聯網，先撤回剛才待送出的行程")
        self.assertEqual(self.cal.record(key["operationId"])["state"], "queued")
        decision.decision = "approved"
        await call("calendar_withdraw", key, "只讀快取，撤回待送出的行程")
        self.assertEqual(self.provider_calls, before)
        self.assertEqual(json.JSONDecoder().raw_decode(self.model)[0]["calendar"]["state"], "withdrawn")
        self.offline = False
        self.cal.sync(recover=True)
        self.assertFalse(any(e.get("summary") == "withdraw me" for e in self.events[self.primary].values()))
        await call(
            "local_schedule_write",
            dict(
                action="create",
                localOnly=True,
                idempotencyKey="mapped",
                item=dict(
                    title="tracked",
                    kind="event",
                    allDay=True,
                    start="2026-12-11",
                    end="2026-12-12",
                    timezone="UTC",
                    trackCompletion=True,
                ),
            ),
        )
        row = next(x for x in self.cmd(action="preview")["items"] if x["title"] == "tracked")
        self.cmd(
            action="transfer",
            account=self.primary,
            calendarId=self.primary,
            selected={row["source"]: row["manifest"]},
        )
        self.cal.sync(recover=True)
        count = len(self.writes)
        for action, state in [("complete", "completed"), ("skip", "skipped"), ("reopen", "pending")]:
            await call("schedule_list", dict(start="2026-12-09", end="2026-12-15", timezone="UTC"))
            items = json.JSONDecoder().raw_decode(self.model)[0]["items"]
            row = next(x for x in items if x["item"]["title"] == "tracked")
            self.assertEqual(row["source"], "google")
            result = await call(
                "local_schedule_write",
                dict(
                    action=action,
                    id=row["scheduleId"],
                    scope="this",
                    expectedRevision=row["revision"],
                    occurrenceDate=row["occurrenceDate"],
                    idempotencyKey=str(uuid.uuid4()),
                ),
            )
            self.assertEqual(result["outcome"], "reply_received")
            self.assertEqual(
                next(x for x in self.view()["items"] if x["item"]["title"] == "tracked")["state"], state
            )
        self.assertEqual(len(self.writes), count)


        # Web cannot borrow a Qt review. Only the signed preview + confirmation
        # may submit a calendar command to this loopback fixture.
        from open_llm_vtuber.agent_workspace import web_calendar as web
        from open_llm_vtuber.agent_workspace.records import WorkError
        executor.reviews = None
        for actor in ("kuro_01", "yumi_01"):
            receipt = dict(source="web")
            body = create(summary="fixture " + actor)
            body.pop("account")
            body.pop("calendarId")
            offer = lambda name, args: web.offer_create(receipt, name, args)
            row = await call("google_write", body, offer=offer)
            self.assertEqual(row["reason_code"], "confirmation_unavailable")
            self.assertFalse(row["may_have_executed"])
            self.assertNotIn("primary-test", json.dumps(receipt))
            draft = receipt["calendarDraft"]
            self.assertEqual(draft["operationId"], body["operationId"])
            command, request = draft["command"], draft["operationId"]
            preview = web._invoke(actor, "preview", dict(command=command), None, False)
            apply = dict(command=command, previewId=preview["previewId"], confirmed=True)
            for bad, payload in (("other", apply), (actor, dict(apply, confirmed=False)),
                                 (actor, dict(apply, command=dict(command, changes=create()["changes"])))):
                with self.assertRaises(WorkError):
                    web._invoke(bad, "apply", payload, request, True)
            self.assertEqual(len(self.writes), count)
            for _ in range(2):
                op = web._invoke(actor, "apply", apply, request, True)
                self.assertEqual(op["calendar"]["operationId"], request)
            count += 1
            self.assertEqual(len(self.writes), count)
            read = web._invoke(actor, "receipt", dict(operationId=request), None, False)
            self.assertEqual(read["calendar"]["operationId"], request)
            self.assertFalse(offer("kuro-schedule::google_write", create()))
            self.assertFalse(web.offer_create(dict(source="qt"), "kuro-schedule::google_write", create()))
            self.assertFalse(web.offer_create(dict(source="web"), "kuro-schedule::google_write", dict(create(), action="cancel")))
            receipt = dict(source="web")
            await call("local_schedule_write", dict(local, idempotencyKey=str(uuid.uuid4())), offer=offer)
            self.assertEqual(receipt["calendarDraft"]["command"]["provider"], "local")


class RoleReload(unittest.IsolatedAsyncioTestCase):
    async def test_managed_role_after_temporarily_disabled_role(self):
        from types import SimpleNamespace as NS
        from unittest.mock import AsyncMock, Mock
        from open_llm_vtuber import service_context as ctx

        def role(enabled):
            agent = NS(use_mcpp=enabled, mcp_enabled_servers=["kuro-web"])
            return NS(
                agent_config=NS(agent_settings=NS(basic_memory_agent=agent)),
                model_dump=lambda: {},
                conf_name="test",
                conf_uid="test",
                character_name="Calendar fixture",
            )

        current = NS(
            character_config=role(False),
            system_config=Mock(),
            load_from_config=AsyncMock(),
            live2d_model=NS(model_info={}),
        )
        for enabled in (False, True):
            incoming = role(enabled)
            with (
                patch.dict(os.environ, KURO_CORE_INSTANCE="test"),
                patch.object(ctx, "read_yaml", return_value={"character_config": {"synthetic": True}}),
                patch.object(ctx, "validate_config", return_value=NS(character_config=incoming)),
            ):
                await ctx.ServiceContext.handle_config_switch(current, AsyncMock(), "conf.yaml")
            current.load_from_config.assert_awaited()
            current.load_from_config.reset_mock()
            self.assertEqual(
                "kuro-schedule"
                in incoming.agent_config.agent_settings.basic_memory_agent.mcp_enabled_servers,
                enabled,
            )
