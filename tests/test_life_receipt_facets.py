"""P9. Synthetic host and journal, with both characters' own read surfaces."""
from unittest import IsolatedAsyncioTestCase, TestCase

import test_life_v3 as fixture
from open_llm_vtuber.agent_workspace import life, life_actions, life_social

K, Y, at = fixture.K, fixture.Y, fixture.at


class Facets(TestCase):
    def test_independent_activity_facets(self):
        edit = dict(tool="patch_text_file", ok=True)
        calculation = dict(tool="calculate", ok=True)
        read = dict(tool="read_personal_file", ok=True)
        for purpose, tools, outcome, expected in (
            ("create", [edit], "activity", ["edit"]),
            ("think", [calculation], "activity", ["calculation"]),
            ("read", [read], "activity", ["research"]),
            ("create", [dict(edit, replay=True)], "activity", ["replay"]),
            ("think", [dict(calculation, ok=False)], "activity", ["unresolved"]),
            ("create", [edit, calculation, read, edit], "saved",
             ["edit", "calculation", "research", "creation", "saved"]),
            ("experiment", [dict(tool="run_project", ok=True, exit=0, artifactCount=1)], "activity",
             ["research", "creation"]),
            ("experiment", [dict(tool="run_project", ok=True, exit=0, artifactCount=1, replay=True)], "activity",
             ["replay"]),
        ):
            with self.subTest(purpose=purpose, tools=tools):
                pick = dict(choice="new", purpose=purpose, draft=outcome == "saved",
                            reasoning=dict(tools=tools))
                item = life_actions.evidence(pick, {}, [], outcome)
                self.assertEqual(item["categories"], expected)
                if expected == ["replay"]:
                    self.assertEqual(item["status"], "replayed")
                    self.assertNotIn("發布", life_actions.reflection(item, outcome))

    def test_join_needs_a_new_success(self):
        for flags in (dict(replay=True), dict(ok=False), dict(outcome="result_unknown")):
            self.assertFalse(life_social._participated(dict(dict(tool="calculate", ok=True), **flags)))

    def test_save_needs_the_owners_revision(self):
        steps = [dict(job="job", state="done", result={}) for _ in range(4)]
        steps[0]["result"] = dict(choice="new", purpose="create")
        steps[3]["result"] = dict(revision="other")
        item = life_actions.detail(steps, "saved")
        self.assertEqual(item["categories"], ["unresolved"])
        self.assertNotIn("已保存", item["reflection"])
        steps[3]["result"] = dict(revision="job")
        self.assertEqual(life_actions.detail(steps, "saved")["categories"], ["creation", "saved"])


class ReceiptPaths(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for", "asyncSetUp", "letters", "decide"):
        locals()[method] = getattr(fixture.LifeV3, method)

    async def test_both_desks_keep_each_reply_and_only_own_context(self):
        self.letters()
        y = await self.enable(Y, "two")
        self.decide(K, "social", "invite/" + Y)
        self.responses[K] = "一起看雨嗎？"
        root = await self.enable(first=True)
        await self.settle(root)
        responses = []
        for hour, action in (("09:00", ""), ("14:00", "later"), ("20:00", "accept")):
            self.pick(K, "rest")
            if action:
                self.decide(Y, "social", action + "/" + root)
                self.responses[Y] = "等下再決定。" if action == "later" else "好啊。"
                responses.append((action, life.current(self.db, Y)["id"]))
            keys = [life.current(self.db, actor)["id"] for actor in (Y, K)]
            self.now = at(17, hour)
            for key in keys:
                await self.settle(key)
        for actor in (Y, K):
            thread, = (await self.cmd("life", actor))["sharedLife"]
            start = thread["letters"][0]
            self.assertEqual(start["receivedBy"]["job"], responses[-1][1])
            self.assertEqual([(r["action"], r["job"]) for r in start["responses"]], responses)
            self.assertEqual(thread["joined"], {})
            self.assertNotIn("participation", start)
            if actor == Y:
                self.assertEqual(start["providedTo"]["job"], y)
            else:
                self.assertNotIn(y, str(thread))
            self.assertEqual(thread, (await self.cmd("life", actor))["sharedLife"][0])
            self.assertNotIn("providedTo", str(life_social.context(self.db, actor, self.configs)))

    async def test_wait_event_preserves_base_and_follows_plan_edits(self):
        self.now = at(17, "10:00")
        plan = dict(title="看黃昏", when="2026-12-17T18:00:00+08:00", wake=True)
        ref = (await self.cmd("lifePlan", plan=plan))["plan"]["id"]
        self.decisions[K]["next_intent"] = dict(kind="wait_event", event_ref=ref)
        job = await self.settle(await self.enable(first=True))
        for version, hour, reason in ((1, "14:00", "base"), (2, "12:00", "event"), (3, "14:00", "base")):
            if version == 2:
                await self.cmd("lifePlan", plan=dict(plan, id=ref, expected=1, when="2026-12-17T12:00:00+08:00"))
            if version == 3:
                await self.cmd("lifePlan", plan=dict(id=ref, expected=2, cancel=True))
            view = await self.cmd("life")
            self.assertEqual(view["current"]["id"], job["nextJob"])
            self.assertEqual((view["current"]["due"], view["reason"]), (at(17, hour), reason))
            self.assertEqual(view["plans"][ref]["version"], version)
            item = view["history"][0]["experience"]
            self.assertIn("wait", item["categories"])
            self.assertEqual(item["decision"]["event"], ref)
            self.assertEqual(item["decision"]["eventAt"], at(17, "18:00"))
            self.assertEqual(item["decision"]["eventVersion"], 1)
