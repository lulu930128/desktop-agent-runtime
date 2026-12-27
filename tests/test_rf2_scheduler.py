"""RF2 AC09. Real workspace loop, fixed civil time, no model or real workspace."""
import asyncio
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

import test_autonomous_life as fixture
from test_autonomous_life import K, Y
from open_llm_vtuber.agent_workspace import life, life_budget, life_time, store


class SchedulerTests(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for", "asyncSetUp"):
        locals()[method] = getattr(fixture.LifeTests, method)

    def chat(self):
        self.desktop.channels["fixture"] = {K: "client"}
        turn = asyncio.get_running_loop().create_future()
        self.host.current_conversation_tasks = {"client": turn}
        return turn

    async def completed_without_touch(self, key):
        # Neither advance civil time nor send a command to rescue a lost wake.
        async def wait():
            while self.db.job(key)["state"] != "completed":
                await asyncio.sleep(.005)
        await asyncio.wait_for(wait(), 2)
        self.assertTrue(self.db.job(key)["nextJob"])

    async def test_chat_release_keeps_slot_and_never_reserves_while_waiting(self):
        turn = self.chat()
        key = await self.enable(first=True)
        await self.wait_for(key, "chat")
        due = self.db.job(key)["due"]
        self.assertEqual(due, self.now)
        for _ in range(10):
            self.desk.touch()
            await asyncio.sleep(.002)
        self.assertEqual(len(self.desk._watched_turns), 1)
        self.assertEqual(self.db.db.execute(
            "SELECT count(*) FROM events WHERE job=? AND kind='life_wait' AND reason='chat'",
            (key,)).fetchone()[0], 1)
        self.assertIsNone(self.db.step(key, 0)["attempt"])
        self.now += 120_000
        turn.set_result(None)
        await self.completed_without_touch(key)
        self.assertEqual(life.load(self.db, "lock:" + key)["due"], due)
        self.assertEqual(self.routes, ["one"])
        self.assertFalse(self.desk._watched_turns)
        self.assertEqual(life.snapshot(self.db, K, self.now)["usage"]["spentMs"], 0)

    async def test_pause_during_chat_then_resume_same_period(self):
        turn = self.chat()
        key = await self.enable(first=True)
        await self.wait_for(key, "chat")
        await self.cmd("lifeControl", control="pause", expected=1)
        turn.cancel()
        await asyncio.sleep(.02)
        self.assertIsNone(self.db.step(key, 0)["attempt"])
        await self.cmd("lifeControl", control="resume", expected=2)
        await self.completed_without_touch(key)
        self.assertEqual(self.routes, ["one"])

    async def test_chat_arrives_between_claim_and_model_probe(self):
        original = life_budget.catalog
        turns = []

        async def delayed(profile, **kwargs):
            if not turns and self.desk.active:
                turns.append(self.chat())
                self.now += 70_000
            return await original(profile, **kwargs)

        self.override(patch.object(life_budget, "catalog", delayed))
        key = await self.enable(first=True, minutes=1, limitTime=True)
        await self.wait_for(key, "chat")
        self.assertEqual(self.routes, [])
        self.assertEqual(life.snapshot(self.db, K, self.now)["usage"]["spentMs"], 0)
        attempt = self.db.step(key, 0)["attempt"]
        self.assertTrue(attempt)
        turns[0].set_result(None)
        await self.completed_without_touch(key)
        self.assertNotEqual(self.db.step(key, 0)["attempt"], attempt)
        self.assertEqual(self.routes, ["one"])
        self.assertEqual(life.snapshot(self.db, K, self.now)["usage"]["tokens"], 5)

    async def test_legacy_chat_retry_and_desktop_pause_keep_original_job(self):
        key = await self.enable()
        self.now = self.db.job(key)["due"]
        with self.db.write():
            life.defer(self.db, life.state(self.db, K), self.now + 3000, "chat")
        await self.cmd("pauseAgent", paused=True)
        await self.cmd("pauseAgent", paused=False)
        await self.completed_without_touch(key)
        self.assertEqual(self.routes, ["one"])

    async def test_explicit_event_cancellation_replans_while_waiting(self):
        turn = self.chat()
        key = await self.enable()
        base = self.db.job(key)["due"]
        plan = dict(title="fixture", when="2026-12-17T08:30:00+08:00", wake=True)
        event = (await self.cmd("lifePlan", plan=plan))["plan"]
        self.now = self.db.job(key)["due"]
        self.desk.touch()
        await self.wait_for(key, "chat")
        await self.cmd("lifePlan", plan=dict(id=event["id"], expected=1, cancel=True))
        turn.set_result(None)
        await asyncio.sleep(.02)
        self.assertEqual(self.db.job(key)["due"], base)
        self.assertIsNone(self.db.step(key, 0)["error"])
        self.assertFalse(self.calls)
        self.now = base
        await self.settle(key)
        self.assertEqual(self.routes, ["one"])

    async def test_disable_while_waiting_never_revives(self):
        turn = self.chat()
        key = await self.enable(first=True)
        await self.wait_for(key, "chat")
        await self.cmd("lifeControl", control="disable", expected=1)
        turn.cancel()
        await asyncio.sleep(.02)
        self.assertEqual(self.db.job(key)["state"], "cancelled")
        self.assertIsNone(life.current(self.db, K))
        self.assertFalse(self.calls)

    async def test_settings_change_replans_before_claim(self):
        turn = self.chat()
        key = await self.enable(first=True)
        await self.wait_for(key, "chat")
        self.assertEqual(await self.enable(model="two", bases=["14:00"]), key)
        turn.set_result(None)
        await asyncio.sleep(.02)
        self.assertFalse(self.calls)
        self.now = fixture.at(17, "14:00")
        self.assertEqual(self.db.job(key)["due"], self.now)
        await self.settle(key)
        self.assertEqual(self.routes, ["two"])

    async def test_peer_local_conflict_only_for_shared_resource(self):
        turn = self.chat()
        self.host.client_contexts["client"] = NS(config=NS(local_only=True))
        self.assertTrue(life_budget.foreground_busy(self.desktop, Y, local=True))
        self.assertFalse(life_budget.foreground_busy(self.desktop, Y))
        self.host.client_contexts.clear()
        self.desktop.gateway = NS(active={K: (turn, dict(settings=dict(model="ollama:test")), "client")})
        try:
            self.assertTrue(life_budget.foreground_busy(self.desktop, Y, local=True))
            self.assertFalse(life_budget.foreground_busy(self.desktop, Y))
        finally:
            self.desktop.gateway = None
            turn.cancel()

    async def test_budget_one_query_and_tamper_rejected(self):
        with self.db.write():
            for index in range(100):
                life.put(self.db, f"use:{K}:{index}", dict(phase="write", model="one", start=self.now,
                                                          end=self.now + 2, tokens=3))
        queries = []
        self.db.db.set_trace_callback(queries.append)
        try:
            stats = life_budget.totals(self.db, K, life_time.DEFAULTS, self.now)
        finally:
            self.db.db.set_trace_callback(None)
        self.assertEqual((stats["tokens"], stats["spentMs"], len(stats["recent"])), (300, 200, 20))
        self.assertEqual(len(queries), 1)
        with self.db.write():
            self.db.db.execute("UPDATE commands SET digest='' WHERE operation=?", (f"life:use:{K}:0",))
        with self.assertRaisesRegex(store.WorkError, "invalid_life_receipt"):
            life_budget.totals(self.db, K, life_time.DEFAULTS, self.now)
