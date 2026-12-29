"""Actor-owned journal, file owner, scheduler and reader with scripted decisions."""
import json
import unittest
from unittest.mock import AsyncMock, patch

import test_local_lab as lab
from test_life_v3 import K, Y, at
from open_llm_vtuber.agent_workspace import exploration, life_actions, personal_turn, web_health, web_observation
from kuro_launcher.agent_work_contract import SPACE_ACTORS


class Progress(unittest.IsolatedAsyncioTestCase):
    for method in ("asyncSetUp", "override", "persona", "model", "paper", "start", "stop", "settle",
                   "pick", "create", "enable_personal", "cmd", "enable"):
        locals()[method] = getattr(lab.LocalLab, method)

    def local(self, respond):
        rows = [dict(id=lab.MODEL, provider="ollama", name=lab.local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(lab.local_choices, "discover", AsyncMock(return_value=rows)))
        self.enable_personal(respond)
        factory = lab.author.LLMFactory.create_llm

        def ollama(**options):
            model = factory(**options)
            model._uses_responses = False
            return model
        self.override(patch.object(lab.author.LLMFactory, "create_llm", ollama))

    async def test_game_idea_save_restart_revise(self):
        rule = "畫七顆星，從第一顆出發，每回合往前走一或兩格，先剛好到第七顆者勝。例：走兩格到第三顆。"
        def respond(data, receipts, system):
            if "decision" not in data:
                return self.decisions[Y]
            self.assertIn("玩家選擇", system)
            if data["decision"]["choice"] == "new":
                return dict(text=rule)
            self.assertIn(rule, data["previousRevision"])
            return dict(text=rule + "超過終點就退回原位。")

        self.local(respond)
        self.pick(Y, "new", title="冬夜星圖：把北歐神話變成觀星遊戲")
        self.decisions[Y].update(purpose="create", draft=True)
        key = await self.enable(Y, lab.MODEL, True)
        first = await self.settle(key, polls=3000)
        self.assertEqual(first["outcome"], "saved")
        steps = self.db.steps(key)
        replay = exploration.save(Y, key, steps[0]["result"], steps[2]["result"], steps[1]["result"])
        self.assertEqual(replay["digest"], web_observation._revision(self.db, Y, key)["digest"])
        self.pick(Y, "continue", topic=key)
        self.decisions[Y].update(purpose="explore", draft=False)
        self.now = at(17, "09:00")
        idea = await self.settle(first["nextJob"], polls=3000)
        self.assertEqual(idea["experience"]["categories"], ["thought"])
        self.assertFalse(web_observation._revision(self.db, Y, idea["id"])["notes"])
        await self.stop()
        await self.start()
        self.now = at(17, "14:00")
        self.decisions[Y].update(purpose="create", draft=True)
        final = await self.settle(idea["nextJob"], polls=3000)
        self.assertEqual(final["experience"]["previous"], key)
        topic = exploration.read_history(self.db.path, Y)["topics"][0]
        self.assertIn("退回", exploration.read_revision(Y, topic))
        self.assertEqual(topic["progress"]["saved"], 2)
        self.assertEqual(topic["continuity"]["previousJob"], idea["id"])
        self.assertEqual(topic["continuity"]["question"], "same")
        self.assertEqual(len(list((self.space / SPACE_ACTORS[Y] / key).glob("*.md"))), 2)
        view = (await self.cmd("life", Y))["comparison"]
        self.assertTrue(view["today"]["partialDay"])
        self.assertEqual(view["today"]["counts"], dict(thought=1, creation=2, saved=2))
        next_day = life_actions.comparison(self.db.db, Y, dict(zone="Asia/Taipei"), at(18, "10:00"))
        self.assertEqual(next_day["yesterday"]["counts"], dict(thought=1, creation=1, saved=1))
        self.assertEqual(next_day["today"]["periods"], 0)
        self.assertEqual(view["week"]["latest"]["creation"], final["id"])
        self.assertEqual((await self.cmd("life", K))["comparison"]["week"]["periods"], 0)
        self.assertIn("最近保存", web_health._work(self.db, Y, "Yuki", self.now)[0]["detail"])

    async def test_same_read_stop_then_edit_and_reread(self):
        path = self.space / SPACE_ACTORS[K] / "note.txt"
        path.write_text("one", encoding="utf8")
        def respond(data, receipts, system):
            read = dict(read_personal_file=dict(path="note.txt"))
            if self.decisions[K]["choice"] == "rest":
                return self.decisions[K] if receipts else dict(output=read)
            if len(receipts) == 1:
                return dict(output=dict(read_personal_file=dict(path="NOTE.txt")))
            if len(receipts) == 2:
                self.assertEqual(receipts[-1]["outcome"], "duplicate_stopped")
                return dict(output=dict(append_text_file=dict(path="note.txt", text="two",
                                                              expected_sha256=receipts[0]["sha256"])))
            if len(receipts) in (0, 3):
                return dict(output=read)
            self.assertEqual(receipts[-1]["result"], "onetwo")
            return self.decisions[K]

        self.local(respond)
        self.pick(K, "new", title="筆記")
        self.decisions[K].update(purpose="read", draft=False)
        first = await self.settle(await self.enable(K, lab.MODEL, True), polls=3000)
        self.assertEqual([x["outcome"] for x in first["experience"]["actions"]],
                         ["succeeded", "duplicate_stopped", "succeeded", "succeeded"])
        self.assertEqual(path.read_text(), "onetwo")
        self.assertIn("read_personal_file", first["experience"]["decision"]["offeredTools"])
        history = exploration.read_history(self.db.path, K)
        self.assertNotIn("no_progress_finish_task", str(life_actions.history_for_model(history, autonomous=True)))
        self.assertIn("no_progress_finish_task", str(history))
        self.now = at(17, "09:00")
        self.pick(K, "rest")
        rest = await self.settle(first["nextJob"], polls=3000)
        self.assertTrue(rest["experience"]["actions"][0]["ok"])
        self.assertIn("rest", rest["experience"]["categories"])

    def test_only_same_file_conflict_invalidates(self):
        key = json.dumps(dict(read_personal_file=dict(path="a")))
        seen = {key}
        personal_turn.advance_seen(seen, "save_personal_file", dict(path="b"), dict(ok=True))
        personal_turn.advance_seen(seen, "patch_text_file", dict(path="a"), dict(ok=False, reason="tool_error"))
        self.assertIn(key, seen)
        personal_turn.advance_seen(seen, "patch_text_file", dict(path="a"), dict(ok=False, reason="revision_conflict"))
        self.assertFalse(seen)

    def test_rest_wait_exchange_and_thought_are_independent(self):
        item = life_actions.evidence(dict(choice="rest", purpose="research", exchange={"action":"reply"}),
                                     {}, [], "rest")
        self.assertEqual(item["categories"], ["rest", "exchange"])
        item = life_actions.evidence(dict(choice="continue", purpose="explore", intent=dict(kind="wait_event")),
                                     {}, [], "activity")
        self.assertEqual(item["categories"], ["wait"])
