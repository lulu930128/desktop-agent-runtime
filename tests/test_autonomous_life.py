import asyncio
import json
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

import test_private_activity as v1
from open_llm_vtuber.agent_workspace import life, life_time as clock, life_budget, author, web_work

RAW_CATALOG = life_budget.catalog
K, Y = "kuro_01", "yumi_01"


def at(day, hour):
    return clock.instant(f"2026-12-{day}T{hour}:00+08:00")


class LifeTests(IsolatedAsyncioTestCase):
    for name in (
        "paper",
        "start",
        "stop",
        "override",
        "persona",
        "model",
        "settle",
        "pick",
        "create",
        "enable_personal",
    ):
        locals()[name] = getattr(v1.ActivityTests, name)

    async def asyncSetUp(self):
        await v1.ActivityTests.asyncSetUp(self)
        self.now = at(17, "08:05")
        self.available = True
        self.usage = dict(input_tokens=3, output_tokens=2, cached_tokens=2, reasoning_tokens=1)
        self.routes = []

        async def choices(profile, **kwargs):
            return (
                [dict(id=m, name=m, provider="openai", levels=[], selectable=True) for m in ("one", "two")]
                if self.available
                else []
            )

        self.override(patch.object(life_budget, "catalog", choices))

        def factory(**opts):
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                actor = data["author"]
                self.calls.append((actor, system, data))
                self.routes.append(opts["model"])
                self.assertNotIn("work_default", str(messages))
                self.assertNotIn("provider", str(messages))
                self.assertNotIn("reasoning", str(messages))
                self.assertNotIn("tokens", str(messages))
                self.assertNotIn("lifeSave", str(messages))
                yield json.dumps(
                    dict(text="新作", takeaway="摘要") if "decision" in data else self.decisions[actor]
                )

            return NS(
                _uses_responses=True, chat_completion=respond, model=opts["model"], last_usage=self.usage
            )

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        self.configs[K].work_default_model = "work_default"
        for actor in (K, Y):
            self.pick(actor, "rest")

    async def cmd(self, action, actor=K, **body):
        if action not in ("life", "lifePreview"):
            body.setdefault("operation", uuid4().hex)
        return await self.desk.execute_authorized("fixture", dict(action=action, actor=actor, **body))

    async def enable(self, actor=K, model="one", first=False, transfer=None, **cfg):
        args = dict(transfer=transfer) if transfer else {}
        r = await self.cmd(
            "lifeSave",
            actor,
            first=first,
            expected=life.state(self.db, actor)["version"],
            config=dict(clock.DEFAULTS, model=model, **cfg),
            **args,
        )
        return r["job"]

    async def wait_for(self, key, error):
        for _ in range(350):
            if life.state(self.db, K)["reason"] == error or any(
                t["error"] == error for t in self.db.steps(key)
            ):
                return
            await asyncio.sleep(0.01)
        self.fail(str(self.db.detail(key))[:1000])

    async def test_foreground_group_yields_until_turn_finishes(self):
        self.desktop.channels["fixture"] = {K: "client"}
        self.host.chat_group_manager = NS(get_client_group=lambda uid: NS(group_id="group", members=[1, 2]))
        self.host.current_conversation_tasks = {"group": asyncio.Future()}
        key = await self.enable(first=True)
        await self.wait_for(key, "chat")
        self.assertEqual(self.routes, [])
        self.assertIsNone(life.load(self.db, "lock:" + key))
        self.host.current_conversation_tasks["group"].set_result(None)
        self.now += 3000
        self.assertEqual((await self.settle(key))["outcome"], "rest")
        self.assertEqual(self.routes, ["one"])

    async def test_four_days_and_offline(self):
        key = await self.enable()
        other = await self.enable(Y, "two")
        await self.cmd("lifeControl", Y, control="pause", expected=1)
        for day in (17, 18, 19):
            for hour in ("09:00", "14:00", "20:00"):
                self.now = at(day, hour)
                self.assertEqual(self.db.job(key)["due"], self.now)
                r = await self.settle(key)
                self.assertEqual(r["outcome"], "rest")
                key = r["nextJob"]
                self.assertEqual(life.current(self.db, K)["id"], key)
        self.assertEqual(self.db.job(other)["state"], "queued")
        await self.stop()
        self.now = at(20, "09:00")
        self.pick(K, "new", title="清晨")
        await self.start()
        r = await self.settle(key)
        self.assertEqual(r["outcome"], "saved")
        self.assertEqual(len(list(self.space.rglob("*.md"))), 1)
        self.assertEqual(self.routes, ["one"] * 11)
        self.now = at(24, "15:00")
        self.pick(K, "rest")
        r = await self.settle(r["nextJob"])
        self.assertEqual(self.db.job(r["nextJob"])["due"], at(24, "20:00"))
        self.assertEqual(len(self.routes), 12)

    async def test_intents(self):
        key = await self.enable()
        for day, hour, kind, requested, d, h in [
            (17, "09:00", "default", None, 17, "14:00"),
            (17, "14:00", "revisit", "17T16:30", 17, "16:30"),
            (17, "16:30", "default", None, 17, "20:00"),
            (17, "20:00", "rest_until", "18T11:00", 18, "11:00"),
            (18, "11:00", "revisit", "18T23:30", 18, "14:00"),
            (18, "14:00", "default", None, 18, "20:00"),
            (18, "20:00", "default", None, 19, "08:00"),
            (19, "08:00", "revisit", "18T12:00", 19, "09:00"),
            (19, "09:00", "rest_today", None, 20, "09:00"),
        ]:
            self.now = at(day, hour)
            self.decisions[K]["next_intent"] = dict(kind=kind, requested_at=f"2026-12-{requested}:00+08:00")
            key = (await self.settle(key))["nextJob"]
            self.assertEqual(self.db.job(key)["due"], at(d, h))

    async def test_transfer_is_one_way(self):
        old = await self.create(Y, 1)
        self.db.db.execute("UPDATE jobs SET due=? WHERE id=?", (at(18, "00:50"), old))
        with self.assertRaises(ValueError):
            await self.enable(Y)
        new = await self.enable(Y, transfer=old)
        self.assertEqual(self.db.job(old)["state"], "cancelled")
        self.assertEqual(self.db.job(new)["series"], old)
        self.assertEqual(self.db.job(new)["due"], at(17, "09:00"))
        with self.db.write():
            state = life.state(self.db, Y)
            state["legacy"] = {"id": old, "due": at(18, "00:50")}
            life.put(self.db, Y, state)
        self.assertNotIn("legacy", await self.cmd("life", Y))
        with self.assertRaises(ValueError):
            await self.cmd("lifeControl", Y, control="rollback", expected=1)
        self.assertEqual(life.current(self.db, Y)["id"], new)
        await self.cmd("lifeControl", Y, control="disable", expected=1)
        self.assertIsNone(life.current(self.db, Y))
        self.assertEqual(self.db.job(old)["state"], "cancelled")
        self.assertEqual(self.db.job(new)["state"], "cancelled")

    async def test_budget_display_recovers_before_window(self):
        self.pick(K, "new", title="demo")
        key = await self.enable(first=True, tokens=4)
        await self.wait_for(key, "tokens")
        self.assertEqual((await self.cmd("life"))["reason"], "tokens")
        self.now = at(18, "02:20")
        view = await self.cmd("life")
        self.assertEqual(view["usage"]["spent"], 0)
        self.assertEqual(view["reason"], "window")
        self.assertNotIn("tokens", view["errors"])
        self.assertEqual(view["current"]["due"], at(18, "08:00"))
        self.assertEqual(life.state(self.db, K)["reason"], "tokens")
        self.now = at(18, "08:00")
        await self.settle(key)
        self.assertEqual(self.routes, ["one", "one"])

    async def test_budget_resume_and_lock(self):
        self.pick(K, "new", title="夏")
        key = await self.enable(first=True, tokens=4)
        await self.wait_for(key, "tokens")
        self.assertEqual(self.db.job(key)["due"], at(18, "08:00"))
        self.assertEqual((await self.cmd("life"))["usage"]["tokens"], 5)
        await self.enable(model="two", tokens=50)
        r = await self.settle(key)
        self.assertEqual(self.routes, ["one", "one"])
        self.now = at(17, "09:00")
        self.pick(K, "rest")
        await self.settle(r["nextJob"])
        self.assertEqual(self.routes, ["one", "one", "two"])

    async def test_unknown_and_pause(self):
        self.usage = None
        self.pick(K, "new", title="夏")
        key = await self.enable(first=True)
        await self.settle(key, "blocked")
        s = await self.cmd("life")
        self.assertTrue(s["unknown"])
        self.assertEqual(s["usage"]["unknown"], 1)
        await self.cmd("lifeControl", control="pause", expected=1)
        await self.cmd("lifeControl", control="acknowledge", request=s["unknown"], expected=2)
        self.usage = dict(input_tokens=1, output_tokens=2)
        await self.cmd("lifeControl", control="resume", expected=3)
        await self.settle(key)
        self.assertEqual(len(self.routes), 2)

    async def test_tools_checkpoint(self):
        self.enable_personal(
            lambda data, receipts, sys: {
                "output": self.decisions[K] if receipts else {"list_personal_files": {"path": ""}}
            }
        )
        key = await self.enable(first=True, tokens=4)
        await self.wait_for(key, "tokens")
        await self.stop()
        self.now = at(18, "08:00")
        await self.start()
        await self.settle(key)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual((await self.cmd("life"))["usage"]["tokens"], 5)

    async def test_model_outage(self):
        key = await self.enable()
        self.available = False
        self.now = at(17, "09:00")
        self.desk.touch()
        await self.wait_for(key, "model_unavailable")
        self.assertEqual(self.routes, [])
        self.available = True
        self.now = at(17, "14:00")
        await self.settle(key)
        self.assertEqual(self.routes, ["one"])

    async def test_calendar(self):
        key = await self.enable()
        p = dict(title="節目", when="2026-12-17T08:30:00+08:00", wake=True)
        op = uuid4().hex
        event = (await self.cmd("lifePlan", plan=p, operation=op))["plan"]
        self.assertTrue((await self.cmd("lifePlan", plan=p, operation=op))["replay"])
        self.assertEqual(self.db.job(key)["due"], at(17, "08:30"))
        move = dict(p, id=event["id"], expected=1, when="2026-12-17T08:45:00+08:00")
        with self.assertRaises(ValueError):
            await self.cmd("lifePlan", Y, plan=move)
        with self.assertRaises(ValueError):
            web_work._command(K, "lifeControl", dict(actor=Y, control="disable", expected=1), op, True)
        await self.cmd("lifePlan", plan=move)
        self.assertEqual(self.db.job(key)["due"], at(17, "08:45"))
        await self.cmd("lifePlan", plan=dict(id=event["id"], expected=2, cancel=True))
        self.assertEqual(self.db.job(key)["due"], at(17, "09:00"))
        for _ in range(2):
            self.assertTrue((await self.cmd("lifeExport"))["ok"])
        files = list(self.space.rglob("*.ics"))
        self.assertEqual(len(files), 1)
        self.assertIn("STATUS:CANCELLED", files[0].read_text(encoding="utf8"))
        await self.cmd("lifePlan", plan=p)
        await self.cmd("lifePlan", plan=p)
        self.now = at(17, "08:30")
        await self.settle(key)
        self.assertEqual(len(self.calls), 1)

    async def test_configured_model_adapter_and_local_only(self):
        from open_llm_vtuber.agent_workspace import turn_models, local_choices
        from open_llm_vtuber.agent.stateless_llm import model_usage_meter
        from unittest.mock import AsyncMock

        events, requests = [], []
        profile = self.configs[K]
        profile.character_config.agent_config.llm_configs.openai_llm.model_dump = lambda: dict(
            model="chat-model", base_url="https://api.openai.com/v1", llm_api_key="fixture"
        )
        self.override(patch.object(life_budget, "catalog", RAW_CATALOG))
        self.override(patch.object(turn_models, "launcher", return_value=(None, ["gpt-5.1"], ())))
        self.override(
            patch.object(turn_models, "account_models", AsyncMock(return_value=({"gpt-5.1"}, False)))
        )
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=[])))
        self.override(patch.object(model_usage_meter, "spool", events.append))

        class Stream:
            async def __aiter__(self_stream):
                yield NS(
                    choices=[NS(delta=NS(content=json.dumps(self.decisions[K])), finish_reason="stop")],
                    model="gpt-5.1",
                    usage=NS(prompt_tokens=12, completion_tokens=8),
                )

            async def close(self_stream):
                pass

        async def create(**kwargs):
            requests.append(kwargs)
            return Stream()

        def factory(llm_provider, **opts):
            llm = author.CompatibleLLM(opts["model"], opts["base_url"], llm_api_key="fixture")
            llm.client.chat.completions.create = create
            return llm

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        key = await self.enable(model="gpt-5.1", first=True, thinking="medium")
        r = await self.settle(key)
        self.assertEqual(requests[0]["model"], "gpt-5.1")
        self.assertEqual(requests[0]["reasoning_effort"], "medium")
        self.assertNotIn("gpt-5.1", str(requests[0]["messages"]))
        self.assertNotIn("chat-model", str(requests[0]["messages"]))
        snap = await self.cmd("life")
        self.assertEqual(snap["usage"]["tokens"], 20)
        self.assertEqual(snap["usage"]["recent"][0]["meter"], events[0]["id"])
        profile.local_only = True
        self.assertFalse((await self.cmd("life"))["models"])
        self.now = at(17, "09:00")
        self.desk.touch()
        await self.wait_for(r["nextJob"], "model_unavailable")
        self.assertEqual(len(requests), 1)

    async def test_midnight_and_runtime_limit(self):
        self.now = at(17, "23:59")
        c = dict(clock.DEFAULTS, model="one", start="20:00", end="02:00", bases=["00:30", "22:00"])
        self.assertEqual(clock.opening(c, at(18, "02:00")), at(18, "20:00"))
        self.assertEqual(clock.base(c, self.now), at(18, "00:30"))
        start = self.now
        self.now = at(18, "00:01")
        with self.db.write():
            life.put(self.db, "use:" + K + ":cross", dict(job="x", phase="write", start=start, end=self.now))
        self.assertEqual(life_budget.totals(self.db, K, c, start)["activeMs"], 60000)
        self.now = at(18, "00:01")
        self.assertEqual(life_budget.totals(self.db, K, c, self.now)["activeMs"], 60000)
        key = await self.enable(first=True, minutes=1, limitTime=True, allDay=True)
        await self.wait_for(key, "time")
        self.assertFalse(self.calls)
        self.now += 1000
        await self.cmd("lifeControl", control="reset", expected=1)
        self.assertEqual((await self.settle(key))["outcome"], "rest")

    async def test_source_failure_and_offline_save(self):
        self.pick(K, "new", title="潮汐", query="ocean circulation")
        self.http_status = 503
        key = await self.enable(first=True)
        r = await self.settle(key)
        self.assertEqual(r["outcome"], "source_unavailable")
        self.pick(K, "new", title="雲")
        folder = self.space / "Kuro"
        folder.rename(self.space / "offline")
        self.now = at(17, "09:00")
        self.desk.touch()
        await self.wait_for(r["nextJob"], "activity_space_unavailable")
        count = len(self.calls)
        (self.space / "offline").rename(folder)
        await self.stop()
        self.now = at(17, "14:00")
        await self.start()
        r = await self.settle(r["nextJob"])
        self.assertEqual(r["outcome"], "saved")
        self.assertEqual(len(self.calls), count)
        self.assertEqual(len(list(self.space.rglob("*.md"))), 1)

    async def test_restore_after_rename_before_receipt(self):
        import os
        from open_llm_vtuber.memory_maintenance import snapshot_workspace
        from open_llm_vtuber.agent_workspace import exploration

        self.pick(K, "new", title="紙鶴")
        snapshot = self.root / "recovered-life.sqlite3"
        original = exploration.save

        def snapshot_after_save(*args):
            result = original(*args)
            snapshot_workspace(self.db.path, snapshot)
            return result

        with patch.object(exploration, "save", snapshot_after_save):
            key = await self.enable(first=True)
            first = await self.settle(key)
        before = await self.cmd("life")
        await self.stop()
        os.environ["KURO_AGENT_WORK_FILE"] = str(snapshot)
        await self.start()
        restored = await self.settle(key)
        after = await self.cmd("life")
        self.assertEqual(first["steps"][3]["result"], restored["steps"][3]["result"])
        self.assertEqual(self.db.db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(before["usage"]["recent"], after["usage"]["recent"])
        self.assertEqual(after["usage"]["tokens"], 10)
        self.assertEqual(after["current"]["id"], restored["nextJob"])
        self.assertEqual(after["current"]["due"], at(17, "09:00"))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(list(self.space.rglob("*.md"))), 1)

    async def test_handoff_active_and_reentry(self):
        old = await self.create(Y, 1)
        self.db.claim(old, self.db.step(old, 0))
        await self.enable(Y, transfer=old)
        self.assertEqual(life.current(self.db, Y)["id"], old)
        self.db.finish(self.db.step(old, 0), dict(self.decisions[Y]), "test")
        r = await self.settle(old)
        self.assertEqual(life.current(self.db, Y)["id"], r["nextJob"])
        self.assertEqual(self.db.job(r["nextJob"])["due"], at(17, "09:00"))
        self.assertEqual(self.db.job(r["nextJob"])["repeatDays"], 0)
        await self.stop()
        await self.start()
        self.assertEqual(life.current(self.db, Y)["id"], r["nextJob"])

    async def test_concurrent_controls_and_ambiguous_request(self):
        key = await self.enable()
        await self.stop()
        from open_llm_vtuber.agent_workspace.store import Journal

        j = Journal(self.root / "journal.sqlite3")
        step = j.claim(key, j.step(key, 0))
        session = life_budget.Session(
            NS(journal=j, desktop=self.desktop, configurations=lambda: self.configs), step
        )
        session.item = dict(provider="openai")
        session.before()
        with self.assertRaises(life_budget.Wait):
            session.before()
        j.close()
        await self.start()
        self.assertEqual(self.db.job(key)["state"], "blocked")
        self.assertEqual(self.db.step(key, 0)["state"], "unknown")
        self.assertTrue((await self.cmd("life"))["unknown"])
        self.assertFalse(self.calls)

    async def test_actor_tool_and_event_scope(self):
        def respond(data, receipts, system):
            if not receipts:
                return {
                    "output": {
                        "create_my_plan": {
                            "title": "畫星空",
                            "when": "2026-12-17T21:00:00+08:00",
                            "wake": True,
                        }
                    }
                }
            self.assertTrue(receipts[0]["ok"])
            self.assertNotIn("model", str(receipts))
            return {
                "output": dict(self.decisions[K], next_intent=dict(kind="wait_event", event_ref="foreign"))
            }

        self.enable_personal(respond)
        r = await self.settle(await self.enable(first=True))
        self.assertTrue(any(e["kind"] == "life_fallback" for e in r["events"]))
        self.assertEqual(len((await self.cmd("life"))["plans"]), 1)
        self.assertFalse((await self.cmd("life", Y))["plans"])
        self.assertEqual(self.db.job(r["nextJob"])["due"], at(17, "09:00"))
