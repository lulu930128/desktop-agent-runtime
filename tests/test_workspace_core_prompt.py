import json
import unittest
from pathlib import Path

from open_llm_vtuber.agent_workspace.receipts import Receipts


class WorkspaceCorePrompt(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from test_lululab_runtime import WorkspaceTest
        self.w = WorkspaceTest()
        self.w.addCleanup = self.addCleanup
        self.w.addAsyncCleanup = self.addAsyncCleanup
        await self.w.asyncSetUp()
        self.target = {"actor": "kuro"}
        self.core = "  synthetic-core-line\n\nkeep trailing spaces  "

    async def read(self, **target):
        return await self.w.api("settings", dict(self.target, view="prompts", **target))

    async def change(self, text, scope="global", **options):
        version = (await self.read())["version"]
        return await self.w.api("settingsUpdate", dict(self.target, scope=scope, settingsVersion=version,
            patch={"coreInstructions": text}), write=True, **options)

    async def turn(self, **target):
        receipt = await self.w.finish(await self.w.api("send", dict(target, message="sample"), write=True))
        _, prompt, messages, tools = self.w.calls[-1]
        for data in (receipt, messages, tools):
            self.assertNotIn("synthetic-core-line", json.dumps(data))
        return receipt, prompt

    async def test_read_write_replay_isolation_and_conflicts(self):
        from test_lululab_runtime import uid
        self.assertEqual((await self.read())["coreInstructions"], "")
        version = (await self.read())["version"]
        args = dict(self.target, scope="global", settingsVersion=version, patch={"coreInstructions": self.core})
        request = uid()
        result = await self.w.api("settingsUpdate", args, request=request)
        replay = await self.w.api("settingsUpdate", args, request=request)
        self.assertEqual(result, replay)
        self.assertNotIn("synthetic-core-line", json.dumps(result))
        self.assertNotIn("synthetic-core-line", json.dumps(await self.w.api("settings", self.target)))
        self.assertEqual((await self.read(actor="yuki"))["coreInstructions"], self.core)
        self.assertNotEqual(result["version"], version)
        await self.w.api("settingsUpdate", dict(args, patch={"coreInstructions": "stale"}), write=True, status=409)
        for scope in ("role", "conversation", "project", "device", "selection"):
            await self.change(self.core, scope, status=400)
        await self.w.api("settingsUpdate", dict(self.target, scope="global", patch=args["patch"]), write=True, status=400)
        await self.w.api("settings", dict(self.target, view="prompts"), qt=True, status=400)
        await self.change(self.core, qt=True, status=400)
        for patch in ({"style": "global-style"}, {"style": None}, {"model": None, "thinking": None}):
            await self.w.api("settingsUpdate", dict(self.target, scope="global", patch=patch), write=True)
            self.assertEqual((await self.read())["coreInstructions"], self.core)
        db = self.w.g.store.db
        second = Receipts(Path(db.execute("pragma database_list").fetchone()[2]))
        try:
            self.assertEqual(second.read(("global",))["coreInstructions"], self.core)
        finally:
            second.db.close()
        await self.change("x" * 32769, status=400)
        self.assertEqual((await self.read())["coreInstructions"], self.core)
        await self.change(" \n\t ".encode().decode())
        self.assertEqual((await self.read())["coreInstructions"], "")
        self.assertNotIn("coreInstructions", self.w.g.store.read(("global",)))
        self.assertTrue(all("synthetic-core-line" not in r[0] for r in db.execute("select coalesce(result,'') from requests")))

    async def test_provider_prompt_for_existing_histories_and_native_qt(self):
        from test_lululab_runtime import uid
        prior, plain = await self.turn(actor="kuro")
        self.assertNotIn("[Workspace Core Instructions]", plain)
        await self.change(self.core)
        proj = await self.w.project(instructions="synthetic-project-rule", style="synthetic-project-style")
        for actor in ("kuro", "yuki"):
            outside = dict(actor=actor)
            if actor == "kuro":
                outside["history"] = prior["history"]
            _, prompt = await self.turn(**outside)
            self.assertEqual(prompt.count(self.core), 1)
            self.assertNotIn("synthetic-project-rule", prompt)
            inside, prompt = await self.turn(actor=actor, project=proj["id"])
            self.assertEqual(prompt.count(self.core), 1)
            self.assertIn("synthetic-project-rule", prompt)
            self.assertIn("[Response Style]\nsynthetic-project-style", prompt)
            target = dict(actor=actor, history=inside["history"], project=proj["id"])
            await self.w.api("settingsUpdate", dict(target, scope="conversation", patch={"style":"conversation-style"}), write=True)
            _, prompt = await self.turn(**target)
            self.assertEqual(prompt.count(self.core), 1)
            self.assertIn("[Response Style]\nconversation-style", prompt)
            self.assertNotIn("[Response Style]\nsynthetic-project-style", prompt)
        request = uid()
        await self.w.host._route_message(self.w.qt, "qt", dict(type="text-input", client_uid="qt", conf_uid="kuro",
            context_id=self.w.kuro.qt_history_context_id, history_uid=self.w.kuro.history_uid, request_id=request, text="sample"))
        await self.w.finish(dict(id=request, actor="kuro"))
        self.assertNotIn(self.core, self.w.calls[-1][1])
        await self.change("")
        _, after = await self.turn(actor="kuro", history=prior["history"])
        self.assertNotIn("[Workspace Core Instructions]", after)
        self.assertNotIn(self.core, after)
        self.assertTrue(all("synthetic-core-line" not in r[0] for r in self.w.g.store.db.execute("select coalesce(result,'') from requests")))
