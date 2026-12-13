import json, os, time, unittest, uuid, asyncio
from datetime import date, timedelta
from unittest.mock import patch
from calendar_fixture import Fixture, TARGET, create
from kuro_core.calendar_service import Calendar
from kuro_core import calendar_transfer as transfer


class Unified(Fixture, unittest.TestCase):
    def local(self, title="local", **kw):
        item = (
            dict(title=title, kind="event", timezone="UTC", allDay=True, start="2026-09-12", end="2026-09-13")
            | kw
        )
        return self.api(
            dict(action="create", item=item, confirmed=True, idempotencyKey=str(uuid.uuid4())), "mutate"
        )

    def edit(self, row, action, day, scope="this", item=None):
        body = dict(
            action=action,
            id=row["id"],
            expectedRevision=row["revision"],
            occurrenceDate=day,
            scope=scope,
            confirmed=True,
            idempotencyKey=str(uuid.uuid4()),
        )
        if item:
            body["item"] = item
        return self.api(body, "mutate")

    def preview(self):
        return self.cmd(action="preview")["items"]

    def submit(self):
        selected = {x["source"]: x["manifest"] for x in self.preview() if x["state"] == "eligible"}
        body = dict(action="transfer", selected=selected, **TARGET)
        self.assertEqual(self.cmd(**body)["state"], "submitted")
        return body

    def view_range(self, start, end):
        return self.api(route=f"view?start={start}&end={end}&timezone=UTC&limit=500")

    def wait(self, check):
        deadline = time.perf_counter() + 6
        while not check():
            if time.perf_counter() > deadline:
                self.fail("worker did not converge")
            time.sleep(0.02)

    def test_draft_queue_and_switch(self):
        draft = create()
        draft.pop("account")
        draft.pop("calendarId")
        r = self.cmd(**draft)
        self.assertEqual(r["state"], "draft")
        self.connect()
        self.cal.sync(recover=True)
        self.assertFalse(self.writes)
        self.offline = True
        queued = self.cmd(**dict(create(), draftId=r["operationId"]))
        self.assertEqual((queued["state"], queued["dispatched"]), ("queued", False))
        other = self.cmd(**create())
        self.assertEqual(self.cmd(action="withdraw", operationId=other["operationId"])["state"], "withdrawn")
        self.offline = False
        self.cmd(action="preferences", calendarId="other")
        self.cal.sync(recover=True)
        self.assertFalse(self.writes)
        self.cmd(action="preferences", calendarId=self.primary)
        self.server.stop()
        self.boot()
        Calendar.start(self.cal)
        self.wait(lambda: self.cal.record(queued["operationId"])["state"] == "applied")
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0][1], queued["eventId"])
        self.assertEqual(self.cal.record(r["operationId"])["state"], "withdrawn")

    def test_read_only_destination_keeps_draft(self):
        self.other_role = "reader"
        self.connect()
        self.cmd(action="preferences", calendarId="other")
        self.cal.sync()
        self.assertFalse(self.cal.status()["destination"]["writable"])
        draft = self.cmd(**dict(create(), calendarId="other"))
        self.assertEqual(
            (draft["state"], draft["reason"], draft["applied"]), ("draft", "read_only_calendar", False)
        )
        self.cmd(action="preferences", calendarId=self.primary)
        self.cal.sync(recover=True)
        self.assertEqual(self.cal.record(draft["operationId"])["calendarId"], "other")
        self.assertFalse(self.writes)

    def test_queued_edit_etag(self):
        self.connect()
        r = self.cmd(**create())
        self.offline = True
        edit = dict(
            **TARGET,
            action="update",
            operationId=str(uuid.uuid4()),
            changes={"summary": "old"},
            eventId=r["eventId"],
            etag=r["event"]["etag"],
        )
        self.assertEqual(self.cmd(**edit)["state"], "queued")
        self.offline = False
        self.events[self.primary][r["eventId"]].update(etag="phone", summary="phone")
        self.cal.sync(recover=True)
        self.assertEqual(self.cal.record(edit["operationId"])["reason"], "etag_conflict")
        self.assertEqual(len(self.writes), 1)

    def test_background_and_snapshot(self):
        self.connect()
        today = date.fromisoformat(self.api(route="agenda")["startDate"])
        e = dict(
            id="phone",
            summary="phone",
            etag="a",
            eventType="fromGmail",
            start={"date": str(today)},
            end={"date": str(today + timedelta(days=1))},
        )
        self.events[self.primary]["phone"] = e
        t = time.perf_counter()
        Calendar.start(self.cal)
        self.wait(lambda: self.api(route="agenda")["total"] == 1)
        first = self.api(route="agenda")
        print("fixture sync ms", round((time.perf_counter() - t) * 1000), "list pages", len(self.queries))
        self.assertEqual(
            first["version"], self.view_range(str(today), str(today + timedelta(days=1)))["version"]
        )
        self.assertFalse(self.cmd(action="get", **TARGET, eventId="phone")["capabilities"]["edit"])
        self.cal.wake.set()
        self.wait(lambda: self.cal.read()["lastSync"] != first["calendar"]["lastSync"])
        self.assertEqual(first["version"], self.api(route="agenda")["version"])
        e.update(summary="changed", etag="b")
        self.cal.wake.set()
        self.wait(lambda: self.api(route="agenda")["items"][0]["title"] == "changed")
        self.assertNotEqual(first["version"], self.api(route="agenda")["version"])
        e.update(status="cancelled")
        self.cal.wake.set()
        self.wait(lambda: self.api(route="agenda")["total"] == 0)
        self.assertFalse(self.writes)

    def test_single_exceptions_rollback_and_restart(self):
        self.connect()
        a = self.local()
        b = self.local("cancel")
        self.edit(a, "update", "2026-09-12", item=dict(a["item"], title="effective"))
        self.edit(b, "cancel", "2026-09-12")
        self.assertIn("cancelled_occurrence", [x["state"] for x in self.preview()])
        body = self.submit()
        transfer.process(self.cal, self.cal.read())
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0][2]["summary"], "effective")
        self.server.stop()
        self.boot()
        self.cal.sync(recover=True)
        self.cmd(**body)
        self.cal.sync(recover=True)
        self.assertEqual(len(self.writes), 1)
        rows = self.view_range("2026-09-11", "2026-09-15")["items"]
        self.assertEqual([r["source"] for r in rows], ["google"])
        self.events[self.primary].clear()
        self.assertEqual(self.cmd(action="compare", source=a["id"])["remote"]["status"], "remote_missing")
        self.cmd(action="rollback", source=a["id"])
        self.assertEqual(self.view_range("2026-09-11", "2026-09-15")["items"][0]["scheduleId"], a["id"])
        self.assertEqual(len(self.writes), 1)

    def test_deleted_before_switch_and_revision_race(self):
        self.connect()
        a = self.local()
        b = self.local()
        self.submit()
        transfer.process(self.cal, self.cal.read())
        self.edit(a, "update", "2026-09-12", item=dict(a["item"], title="newer"))
        mapping = {x["source"]: x for x in self.preview()}
        self.events[self.primary][mapping[b["id"]]["remote"]] = dict(
            id=mapping[b["id"]]["remote"], status="cancelled"
        )
        self.cal.sync(recover=True)
        self.assertEqual({r["reason"] for r in self.preview()}, {"source_changed", "remote_missing"})
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(len(self.view_range("2026-09-11", "2026-09-15")["items"]), 2)

    def test_recurrence_oracle(self):
        self.connect()
        self.oracle = True
        self.local("weekly", recurrence=dict(frequency="weekly", interval=2, weekdays=[0, 2]))
        self.local(
            "monthly", start="2026-01-31", end="2026-02-01", recurrence=dict(frequency="monthly", count=3)
        )
        self.local(
            "gap",
            allDay=False,
            timezone="America/New_York",
            start="2026-03-07T02:30:00-05:00",
            end="2026-03-07T03:30:00-05:00",
            recurrence=dict(frequency="daily", count=3),
        )
        split = self.local("before", recurrence=dict(frequency="daily", count=8))
        self.edit(
            split,
            "update",
            "2026-09-15",
            scope="future",
            item=dict(
                split["item"],
                title="after",
                start="2026-09-15",
                end="2026-09-16",
                recurrence=dict(frequency="daily", count=2),
            ),
        )
        seq = self.local("except", recurrence=dict(frequency="daily", count=3))
        seq = self.edit(seq, "cancel", "2026-09-13")
        self.edit(
            seq,
            "update",
            "2026-09-14",
            item=dict(seq["item"], title="moved", recurrence=None, start="2026-09-18", end="2026-09-19"),
        )
        self.submit()
        self.cal.request_window("2026-01-01", "2026-10-01")
        self.cal.sync(recover=True)
        self.assertEqual({x["state"] for x in self.preview()}, {"transferred"})
        rows = self.view_range("2026-01-01", "2026-10-01")["items"]
        days = lambda name: [x["item"]["start"][:10] for x in rows if x["item"]["title"] == name]
        weekly = next(w[2] for w in self.writes if w[2].get("summary") == "weekly")
        self.assertEqual(weekly["start"], {"date": "2026-09-21"})
        self.assertEqual(days("weekly"), ["2026-09-21", "2026-09-23"])
        self.assertEqual(days("monthly"), ["2026-01-31", "2026-03-31", "2026-05-31"])
        self.assertEqual(days("gap"), ["2026-03-07", "2026-03-09"])
        self.assertEqual(days("before"), ["2026-09-12", "2026-09-13", "2026-09-14"])
        self.assertEqual(days("after"), ["2026-09-15", "2026-09-16"])
        self.assertEqual(days("except"), ["2026-09-12"])
        self.assertEqual(days("moved"), ["2026-09-18"])

    def test_partial_transfer_crash_and_phone_edit(self):
        self.connect()
        self.local("one")
        self.local("two")
        body = self.submit()
        # Interrupt after remote success but before the transfer step or
        # projection transaction can commit. The original operation survives.
        with patch.object(transfer, "save", side_effect=SystemExit):
            with self.assertRaises(SystemExit):
                transfer.process(self.cal, self.cal.read())
        self.assertEqual(len(self.writes), 1)
        first = self.writes[0][1]
        self.events[self.primary][first].update(summary="phone", etag="changed")
        self.server.stop()
        self.boot()
        self.cal.sync(recover=True)
        self.cmd(**body)
        self.cal.sync(recover=True)
        states = {r["remote"]: r for r in self.preview()}
        self.assertEqual(states[first]["reason"], "remote_changed")
        other = next(r for k, r in states.items() if k != first)
        self.assertEqual(other["state"], "transferred")
        self.events[self.primary][other["remote"]].update(summary="phone-new", etag="changed")
        self.assertTrue(self.cmd(action="rollback", source=other["source"])["changed"])
        self.assertEqual(self.events[self.primary][other["remote"]]["summary"], "phone-new")
        self.assertEqual(len(self.writes), 2)

    def test_batch_and_backup(self):
        self.connect()
        for i in range(33):
            self.local("same title")
        self.local("study", kind="study")
        self.submit()
        Calendar.start(self.cal)
        self.wait(lambda: all(r["state"] in ("transferred", "retain_local") for r in self.preview()))
        self.assertEqual(len({w[1] for w in self.writes}), 33)
        self.assertEqual(len(self.view_range("2026-09-11", "2026-09-15")["items"]), 34)
        route = "view?start=2026-09-11&end=2026-09-15&timezone=UTC&limit=30"
        first = self.api(route=route)
        second = self.api(route=route + "&offset=" + str(first["nextOffset"]))
        self.assertEqual(len({x["id"] for x in first["items"] + second["items"]}), 34)
        self.assertFalse(second["hasMore"])
        backup = next(self.path.parent.glob("*.pre-v5-*.bak"))
        from kuro_core.storage import KuroCoreStore

        old = KuroCoreStore(backup)
        self.assertEqual(old.schema_version(), 4)
        old.initialize()
        old.initialize()
        self.assertEqual(old.schema_version(), 5)

    def test_rate_limit_recovers_same_operation(self):
        self.connect()
        self.local()
        self.submit()
        self.reject = 429
        self.cal.sync(recover=True)
        op = self.preview()[0]["operationId"]
        self.assertEqual(self.cal.record(op)["state"], "retryable")
        self.assertFalse(self.events[self.primary])
        self.reject = 0
        Calendar.start(self.cal)
        self.wait(lambda: self.preview()[0]["state"] == "transferred")
        self.assertEqual(self.writes[0], self.writes[1])
        self.assertEqual(len(self.events[self.primary]), 1)
        self.assertTrue(self.cal.record(op)["applied"])

    def test_actual_model_http(self):
        from pathlib import Path

        app = Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(app)
        with patch.dict(
            os.environ, KURO_CORE_URL=self.url, KURO_CORE_TOKEN="s" * 40, KURO_CORE_INSTANCE="test"
        ):
            asyncio.run(self.model_turns())

    async def model_turns(self):
        from types import SimpleNamespace as NS
        from open_llm_vtuber.agent.agents import basic_memory_agent as module
        from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
        from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM
        from open_llm_vtuber.mcpp.server_registry import ServerRegistry
        from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
        from open_llm_vtuber.mcpp.tool_manager import ToolManager
        from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
        from open_llm_vtuber.mcpp.mcp_client import MCPClient
        from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy

        reg = ServerRegistry()
        adapter = ToolAdapter(reg)
        _, o, c = await adapter.get_tools(["kuro-schedule"])
        manager = ToolManager(o, c, adapter.get_last_formatted_tools_dict())
        manager.bind_discovery(adapter, ["kuro-schedule"])
        executor = ToolExecutor(MCPClient(reg), manager)
        llm = AsyncLLM(model="fixture", base_url=self.base, llm_api_key="fixture")

        def make(role):
            agent = module.BasicMemoryAgent(
                llm,
                role,
                NS(extract_emotion=lambda _: []),
                use_mcpp=True,
                tool_manager=manager,
                tool_executor=executor,
                tts_preprocessor_config=NS(
                    remove_special_char=False,
                    ignore_brackets=True,
                    ignore_parentheses=True,
                    ignore_asterisks=True,
                    ignore_angle_brackets=True,
                ),
                segment_method="regex",
            )
            agent._format_relevant_memory_prompt = lambda _, **kwargs: ""
            return agent

        agent = make("first")

        async def turn(text):
            count = len(self.models)
            with patch.object(module, "suppressed_sources", return_value=set()):
                events = [
                    e
                    async for e in agent.chat(
                        BatchInput(
                            texts=[TextData(source=TextSource.INPUT, content=text)],
                            metadata={"skip_history": True},
                        )
                    )
                ]
            self.assertTrue(events)
            self.assertEqual(len(self.models), count + 1)
            self.assertNotIn("CORE_AGENDA_JSON", str(agent._memory))
            messages = self.models[-1]["messages"]
            prompt = next(m["content"] for m in messages if m["role"] in ("system", "developer"))
            if "CORE_AGENDA_JSON " not in prompt:
                return None
            return json.JSONDecoder().raw_decode(prompt.split("CORE_AGENDA_JSON ", 1)[1])[0]

        self.connect()
        start = self.api(route="agenda")["startDate"]
        e = dict(
            id="live",
            etag="1",
            summary="fixture-title",
            start={"date": start},
            end={"date": str(date.fromisoformat(start) + timedelta(days=1))},
        )
        self.events[self.primary]["live"] = e
        self.cmd(action="sync")
        t = time.perf_counter()
        from open_llm_vtuber.mcpp.schedule_transport import request

        samples = []
        for _ in range(10):
            begin = time.perf_counter()
            self.assertEqual(request("agenda", timeout=1)["contract"], "kuro.core.agenda.v1")
            samples.append(round((time.perf_counter() - begin) * 1000, 1))
        print("agenda ms", sorted(samples))
        t = time.perf_counter()
        first = await turn("你好")
        self.assertIsNotNone(first)
        print(
            "model ms",
            round((time.perf_counter() - t) * 1000),
            "agenda estimated tokens",
            agent._estimate_text_tokens(json.dumps(first, ensure_ascii=False)),
        )
        self.assertEqual(first["items"][0]["title"], "fixture-title")
        self.assertEqual(first["version"], self.api(route="agenda")["version"])
        self.assertNotIn("fixture-title", str(agent._memory))
        e.update(summary="changed", etag="2")
        self.cmd(action="sync")
        self.assertEqual((await turn("再說一次"))["items"][0]["title"], "changed")
        self.assertIsNone(await turn("local files only, no internet"))
        self.assertIsNone(await turn("不要用任何工具"))
        self.offline = True
        self.cmd(action="sync")
        self.cal.wake.clear()
        cached = await turn("no internet, latest schedule")
        self.assertTrue(cached["calendar"]["stale"])
        self.assertFalse(cached["refreshRequested"])
        self.assertFalse(self.cal.wake.is_set())
        self.assertTrue((await turn("最新行程"))["refreshRequested"])
        self.offline = False
        e.update(status="cancelled")
        self.cmd(action="sync")
        self.assertEqual((await turn("行程呢"))["items"], [])
        agent = make("second")
        from datetime import datetime

        class Tomorrow(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(days=1)

        with patch("kuro_core.schedule_api.datetime", Tomorrow):
            self.assertNotEqual((await turn("你好"))["startDate"], start)
        # A non-native compatible wrapper reaches the ordinary no-tools composer.
        agent._llm = NS(chat_completion=llm.chat_completion)
        self.assertEqual((await turn("你好"))["items"], [])
        with patch.object(executor, "_tool_policy", ToolPolicy({"default_mode": "blocked", "tools": {}})):
            self.assertIsNone(await turn("你好"))

    def test_dst_end_and_first_gap(self):
        self.connect()
        self.oracle = True

        def timed(title, begin, end, rule):
            self.local(
                title,
                allDay=False,
                timezone="America/New_York",
                start="2026-03-07T" + begin + ":00-05:00",
                end="2026-03-07T" + end + ":00-05:00",
                recurrence=rule,
            )

        timed("first", "02:30", "03:30", dict(frequency="weekly", weekdays=[6], count=2))
        timed("end-gap", "01:30", "02:30", dict(frequency="daily", count=3))
        timed("duration", "01:30", "03:30", dict(frequency="daily", count=2))
        self.submit()
        self.cal.request_window("2026-03-01", "2026-03-31")
        self.cal.sync(recover=True)
        self.assertEqual({r["state"] for r in self.preview()}, {"transferred"})
        rows = [x["item"] for x in self.view_range("2026-03-01", "2026-03-31")["items"]]
        self.assertEqual([x["start"][:10] for x in rows if x["title"] == "first"], ["2026-03-15"])
        self.assertEqual(
            [x["start"][:10] for x in rows if x["title"] == "end-gap"], ["2026-03-07", "2026-03-09"]
        )
        changed = next(x for x in rows if x["title"] == "duration" and x["start"].startswith("2026-03-08"))
        self.assertEqual(changed["start"], "2026-03-08T01:30:00-05:00")
        self.assertEqual(changed["end"], "2026-03-08T03:30:00-04:00")

    def test_open_rule_compatibility(self):
        self.connect()
        for title, begin, end in [
            ("gap", "01:30", "02:30"),
            ("duration", "01:30", "03:30"),
            ("ordinary", "09:00", "10:00"),
        ]:
            self.local(
                title,
                allDay=False,
                timezone="America/New_York",
                start="2026-03-07T" + begin + ":00-05:00",
                end="2026-03-07T" + end + ":00-05:00",
                recurrence=dict(frequency="daily"),
            )
        self.local(
            "fixed",
            allDay=False,
            timezone="Asia/Taipei",
            start="2026-03-07T01:30:00+08:00",
            end="2026-03-07T02:30:00+08:00",
            recurrence=dict(frequency="daily"),
        )
        transfer.transition_days.cache_clear()
        started = time.perf_counter()
        rows = {r["title"]: r for r in self.preview()}
        cold = time.perf_counter() - started
        started = time.perf_counter()
        self.assertEqual(len(self.preview()), 4)
        print("preview ms cold/warm", round(1000 * cold), round(1000 * (time.perf_counter() - started)))
        for name, reason in [("gap", "infinite_end_gap"), ("duration", "infinite_duration_change")]:
            self.assertEqual(
                (rows[name]["state"], rows[name]["reason"], rows[name]["differenceDate"]),
                ("needs_review", reason, "2026-03-08"),
            )
        for name in ("ordinary", "fixed"):
            self.assertEqual(rows[name]["state"], "eligible")
            self.assertNotIn("UNTIL", str(rows[name]["changes"]))
        self.assertFalse(self.writes)

    def test_original_identity_and_calendar_timezone(self):
        self.calendar_zone = "Pacific/Honolulu"
        self.connect()
        self.oracle = True
        row = self.local(
            "islands", timezone="Pacific/Kiritimati", recurrence=dict(frequency="daily", count=1)
        )
        self.edit(row, "update", "2026-09-12", item=dict(row["item"], title="metadata only", recurrence=None))
        self.submit()
        self.cal.request_window("2026-09-11", "2026-09-20")
        self.cal.sync(recover=True)
        mapping = self.preview()[0]
        self.assertEqual(mapping["state"], "transferred")
        self.assertEqual(self.instance_queries[0]["originalStart"], "2026-09-12T00:00:00-10:00")
        path = self.cal.google.events(self.primary) + "/" + mapping["remote"] + "/instances"

        def query(**args):
            return [e for p in self.cal.google.pages(path, args) for e in p["items"]]

        def window(a, b, offset="-10:00"):
            return query(timeMin=a + "T00:00:00" + offset, timeMax=b + "T00:00:00" + offset)

        self.assertEqual(window("2026-09-12", "2026-09-13", "+14:00"), [])
        event = window("2026-09-12", "2026-09-13")[0]
        self.assertEqual((event["start"], event["end"]), ({"date": "2026-09-12"}, {"date": "2026-09-13"}))
        self.assertEqual(
            (self.writes[-1][0], self.writes[-1][1], self.writes[-1][-1]), ("PATCH", event["id"], "instance")
        )
        events = self.events[self.primary]
        moved = events.pop(event["id"])
        moved.update(
            id="opaque-instance", etag="phone-etag", start={"date": "2026-09-18"}, end={"date": "2026-09-19"}
        )
        events[moved["id"]] = moved
        self.assertEqual(window("2026-09-12", "2026-09-13"), [])
        self.assertEqual(window("2026-09-18", "2026-09-19")[0]["id"], moved["id"])
        found = transfer.instance(self.cal, mapping, "2026-09-12")
        self.assertEqual((found["id"], found["etag"]), ("opaque-instance", "phone-etag"))
        result = self.cmd(
            action="update",
            operationId=str(uuid.uuid4()),
            scope="instance",
            eventId=found["id"],
            etag=found["etag"],
            originalStartTime=found["originalStartTime"],
            changes={"summary": "updated"},
            **TARGET,
        )
        self.assertTrue(result["applied"])
        self.assertEqual((self.writes[-1][1], self.writes[-1][-1]), ("opaque-instance", "phone-etag"))

    def test_mixed_kind_preview_isolated(self):
        self.connect()
        task = dict(title="task", kind="deadline", timezone="UTC", allDay=True, due="2026-09-13")
        self.edit(self.local(), "update", "2026-09-12", item=task)
        self.edit(
            self.local("mixed", recurrence=dict(frequency="daily", count=2)),
            "update",
            "2026-09-12",
            item=task,
        )
        self.local("normal")
        rows = {r["title"]: r for r in self.preview()}
        self.assertEqual((rows["task"]["kind"], rows["task"]["state"]), ("deadline", "retain_local"))
        self.assertEqual(rows["mixed"]["reason"], "mixed_local_task_exception")
        self.submit()
        self.cal.sync(recover=True)
        self.assertEqual([w[2]["summary"] for w in self.writes], ["normal"])
        self.assertIn("transferred", [r["state"] for r in self.preview()])

    def test_phone_rule_owns_new_instances(self):
        self.connect()
        source = self.local(
            "weekly",
            allDay=False,
            start="2026-09-14T09:00:00+00:00",
            end="2026-09-14T10:00:00+00:00",
            recurrence=dict(frequency="weekly", weekdays=[0]),
            trackCompletion=True,
        )
        self.submit()
        self.cal.sync(recover=True)
        master = self.preview()[0]["remote"]
        remote = self.events[self.primary]
        remote[master].update(recurrence=["RRULE:FREQ=DAILY;BYHOUR=9,14"], etag="phone")
        for hour in ("09", "14"):
            start = dict(dateTime="2026-09-15T" + hour + ":00:00+00:00", timeZone="UTC")
            remote[hour] = dict(
                id=hour,
                etag="phone-" + hour,
                summary=hour,
                recurringEventId=master,
                originalStartTime=start,
                start=start,
                end=dict(dateTime=f"2026-09-15T{int(hour) + 1:02d}:00:00+00:00", timeZone="UTC"),
            )
        self.cal.sync()

        def rows():
            return {x["item"]["title"]: x for x in self.view_range("2026-09-15", "2026-09-16")["items"]}

        count = len(self.writes)
        for action, state in [("complete", "completed"), ("reopen", "pending")]:
            row = rows()["09"]
            self.api(
                dict(
                    action=action,
                    id=row["scheduleId"],
                    expectedRevision=row["revision"],
                    scope="this",
                    occurrenceDate=row["occurrenceDate"],
                    confirmed=True,
                    idempotencyKey=str(uuid.uuid4()),
                ),
                "mutate",
            )
            self.gone = True
            self.cal.sync()
            self.assertEqual((rows()["09"]["state"], rows()["14"]["state"]), (state, "pending"))
        self.cmd(action="rollback", source=source["id"])
        with self.cal.store.connect() as db:
            self.assertIsNone(
                db.execute(
                    "SELECT 1 FROM schedule_occurrences WHERE item_id=? AND original_date='2026-09-15'",
                    (source["id"],),
                ).fetchone()
            )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM schedule_instance_metadata WHERE source=?", (source["id"],)
                ).fetchone()[0],
                2,
            )
        self.assertEqual(len(self.writes), count)

    def test_mapped_notification_and_completion(self):
        self.connect()
        self.server.schedule.stop_event.set()
        self.server.schedule.window_requested.set()
        self.server.schedule.worker.join()
        custom = dict(enabled=True, minutesBefore=30, allDayTime="08:30", channel="panel")
        a = self.local("custom", notification=custom, trackCompletion=True)
        self.local("disabled")
        self.edit(a, "complete", "2026-09-12")
        self.submit()
        self.cal.sync(recover=True)
        self.cmd(action="preferences", desktopReminders=True)
        self.cal.sync()

        def rows():
            return {r["item"]["title"]: r for r in self.view_range("2026-09-11", "2026-09-15")["items"]}

        self.assertFalse(rows()["disabled"]["item"]["notification"]["enabled"])
        current = rows()["custom"]
        self.assertEqual(current["state"], "completed")
        self.assertEqual(current["item"]["notification"], custom)
        self.assertTrue(current["item"]["trackCompletion"])
        original = current["item"]["google"]
        count = len(self.writes)
        for action, state in [
            ("reopen", "pending"),
            ("skip", "skipped"),
            ("reopen", "pending"),
            ("complete", "completed"),
            ("reopen", "pending"),
        ]:
            response = self.api(
                dict(
                    action=action,
                    confirmed=True,
                    idempotencyKey=str(uuid.uuid4()),
                    scope="this",
                    id=current["scheduleId"],
                    expectedRevision=current["revision"],
                    occurrenceDate=current["occurrenceDate"],
                ),
                "mutate",
            )
            self.assertEqual(response["id"], a["id"])
            self.cal.sync()
            current = rows()["custom"]
            self.assertEqual(current["state"], state)
            self.assertEqual(current["item"]["google"], original)
        self.assertEqual(len(self.writes), count)
        notices = self.server.schedule.notifications
        notices.tick(now="2026-09-12T08:00:00+00:00")
        delivery = next(x for x in notices.read()["items"] if x["scheduleId"] == current["scheduleId"])
        self.assertEqual((delivery["channel"], delivery["dueAt"]), ("panel", "2026-09-12T08:00:00+00:00"))
        self.cmd(action="rollback", source=a["id"])
        self.assertEqual(rows()["custom"]["state"], "pending")

    def test_snooze_takeover_and_rollback(self):
        self.connect()
        self.cmd(action="preferences", desktopReminders=True)
        self.server.schedule.stop_event.set()
        self.server.schedule.window_requested.set()
        self.server.schedule.worker.join()
        row = self.local(
            "notice",
            allDay=False,
            start="2099-01-01T10:10:00+00:00",
            end="2099-01-01T11:00:00+00:00",
            notification=dict(enabled=True, minutesBefore=10, channel="desktop"),
        )
        self.cal.store.advance("2099-01-02")
        notices = self.server.schedule.notifications
        now = "2099-01-01T10:00:00+00:00"
        later = "2099-01-01T10:20:00+00:00"
        notices.tick(now=now)
        notice = notices.read()["items"][0]
        notices.action(dict(action="snooze", id=notice["id"], until=later, confirmed=True), now=now)
        self.submit()
        self.cal.sync(recover=True)
        notices.tick(now=now)
        self.assertIsNone(notices.action(dict(action="claim"), now=now)["delivery"])
        notices.tick(now=later)
        delivery = notices.action(dict(action="claim"), now=later)["delivery"]
        self.assertIsNotNone(delivery)
        notices.action(dict(action="authorize", **delivery), now=later)
        notices.action(dict(action="ack", result="delivered", **delivery), now=later)
        self.cmd(action="rollback", source=row["id"])
        notices.tick(now=later)
        self.assertIsNone(notices.action(dict(action="claim"), now=later)["delivery"])

    def test_changed_queued_source_is_terminal(self):
        self.connect()
        a = self.local()
        self.submit()
        self.offline = True
        transfer.process(self.cal, self.cal.read())
        op = self.preview()[0]["operationId"]
        self.assertEqual(self.cal.record(op)["state"], "queued")
        self.edit(a, "update", "2026-09-12", item=dict(a["item"], title="new"))
        self.offline = False
        self.cal.sync(recover=True)
        r = self.cal.record(op)
        self.assertEqual((r["state"], r["applied"], r["reason"]), ("failed", False, "source_changed"))
        self.assertFalse(self.writes)
