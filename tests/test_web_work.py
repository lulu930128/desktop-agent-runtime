"""Isolated loopback regressions for authenticated work, archives and peer dispatch."""
import asyncio
import base64
import sqlite3
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import test_lululab_runtime as fixture
from open_llm_vtuber import agent_workspace, chat_history_manager


def args(action, actor="kuro", **payload):
    return dict(actor=actor, action=action, payload=payload)


class WebWorkspaceTests(IsolatedAsyncioTestCase):
    context = fixture.WorkspaceTest.context
    api = fixture.WorkspaceTest.api
    finish = fixture.WorkspaceTest.finish
    project = fixture.WorkspaceTest.project

    async def asyncSetUp(self):
        await fixture.WorkspaceTest.asyncSetUp(self)
        self.work = self.desktop.workspace
        self.journal = self.work.journal
        # Exercise the actual scheduler journal, never poll a paper/model service.
        self.work.worker.cancel()
        await asyncio.gather(self.work.worker, return_exceptions=True)
        self.kuro.persona.content_digest = "base"
        self.yuki.persona.content_digest = "base-yuki"

    async def create(self, actor="kuro", mode="discuss", **payload):
        command = args("create", actor, mode=mode, topic="文字", actors=[actor], **payload)
        return (await self.api("workWrite", command, write=True))["job"]

    async def test_unknown_policy_after_publish_is_not_rejected_or_repeated(self):
        from open_llm_vtuber.agent_workspace import web_toolpolicy
        path = self.root / "remote-policy.json"
        path.write_text('{"default_mode":"blocked","tools":{"example::demo":{"mode":"read_only","enabled":true}}}',
                        encoding="utf8")
        settings = web_toolpolicy.ToolPolicySettings(path)
        write = settings.update
        calls = []

        def lost(*values, **kw):
            calls.append(write(*values, **kw))
            raise ValueError("tool_policy_readback_unverified")

        with patch.object(web_toolpolicy, "_settings", return_value=settings), patch.object(settings, "update", lost):
            policy = await self.api("toolPolicyRead", args("list"))
            change = args("remoteUpdate", name="example::demo", enabled=False,
                          confirmed=True, revision=policy["revision"])
            await self.api("toolPolicyWrite", change, qt=True, write=True, status=400)
            self.assertFalse(calls)
            request = fixture.uid()
            for _ in range(2):
                self.assertEqual(await self.api("toolPolicyWrite", change, request=request, status=409),
                                 {"error":"UNKNOWN"})
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0]["persisted"])
            self.assertFalse(next(t["enabled"] for t in settings.read()["tools"] if t["name"]=="example::demo"))
            log = await self.api("toolPolicyRead", args("reviews"))
            self.assertEqual(log["changes"][0]["state"], "unknown")
            self.assertEqual(log["changes"][0]["request"], request)
            self.g.store.save(request, {"error":"UNKNOWN"}, "rejected")
            old = await self.api("toolPolicyRead", args("reviews"))
            self.assertEqual(old["changes"][0]["state"], "unknown")

    async def test_life_owner_contract(self):
        from open_llm_vtuber.agent_workspace import life_budget, life_time
        actors={"kuro_01":self.kuro.config,"yumi_01":self.yuki.config}
        with patch.object(self.work,"configurations",return_value=actors), patch.object(
                life_budget,"catalog",AsyncMock(return_value=[dict(id="synthetic",levels=[],selectable=True)])):
            command=args("lifeSave","kuro_01",config=dict(life_time.DEFAULTS,model="synthetic"),expected=0,first=False)
            await self.api("workRead",command,status=400)
            saved=await self.api("workWrite",command,write=True)
            self.assertEqual(saved["version"],1)
            self.assertTrue((await self.api("workRead",args("life","kuro_01")))["enabled"])
            self.assertFalse((await self.api("workRead",args("life","yumi_01")))["enabled"])
            await self.api("workRead",args("receipt","yumi_01",operation=saved["operation"]),status=400)
            await self.api("workWrite",args("lifeControl","kuro_01",control="disable",expected=1),write=True)
            self.assertFalse((await self.api("workRead",args("life","kuro_01")))["enabled"])

    async def test_explicit_lazy_routes_validate_and_claim_once(self):
        for family in ("work", "archive", "memory", "toolPolicy", "calendar", "speech", "media"):
            module = SimpleNamespace(handle=AsyncMock(return_value={"response": family}))
            body = args("fixture", value=1)
            with patch.object(agent_workspace, "web_" + family.lower(), module, create=True):
                await self.api(family + "Write", body, status=400)
                await self.api(family + "Read", body, write=True, status=400)
                await self.api(family + "Read", dict(body, actor="foreign"), status=400)
                await self.api(family + "Read", dict(body, payload=[]), status=400)
                await self.api(family + "Read", dict(body, source="qt"), status=400)
                module.handle.assert_not_awaited()
                result = await self.api(family + "Read", body)
                self.assertEqual(result, {"response": family})
                module.handle.assert_awaited_once_with(self.g, "kuro", "fixture", {"value": 1}, None, False)
                request = fixture.uid()
                for _ in range(2):
                    self.assertEqual(await self.api(family + "Write", body, request=request), result)
                await self.api(family + "Write", args("other"), request=request, status=409)
                self.assertEqual(module.handle.await_count, 2)
                module.handle.assert_awaited_with(self.g, "kuro", "fixture", {"value": 1}, request, True)
        # A handler unavailable during rollout must not disable an installed family.
        original = __import__

        def partial(name, globals=None, locals=None, fromlist=(), level=0):
            if level == 1 and "web_calendar" in (fromlist or ()):
                raise ImportError("private local path")
            return original(name, globals, locals, fromlist, level)

        with patch("builtins.__import__", side_effect=partial):
            self.assertEqual(await self.api("calendarRead", args("get"), status=503), {"error": "OFFLINE"})
            self.assertIn("actors", await self.api("workRead", args("options")))
            self.assertIn("tasks", await self.api("tasks", {"actor": "kuro"}))
        await self.api("toolpolicyRead", args("get"), status=400)
        denied = await self.http.post("/launcher/workspace", json=dict(op="ai.workRead", args=args("options")))
        self.assertEqual(denied.status_code, 403)

    async def test_scheduled_multi_role_job_replay_and_original_owner(self):
        start = int(time.time()) + 3600
        request = fixture.uid()
        effort = {"kuro": "high", "yuki": "low"}
        body = args("create", mode="research", topic="測試", actors=["yuki", "kuro"], source="arxiv",
                    repeatDays=7, startAt=start, reasoning_effort=effort)
        result = await self.api("workWrite", body, request=request)
        job = result["job"]
        self.assertEqual(result["operation"], UUID(request).hex)
        self.assertEqual(await self.api("workWrite", body, request=request), result)
        for op in (request, result["operation"]):
            receipt = await self.api("workRead", args("receipt", operation=op))
            self.assertEqual(receipt["receipt"]["job"], job)
        self.assertEqual(len(self.journal.overview()["jobs"]), 1)
        self.assertEqual((await self.api("tasks", {"actor": "kuro"}))["tasks"][0]["id"], job)
        overview = await self.api("workRead", args("overview", "yuki", query="測"))
        self.assertEqual([item["id"] for item in overview["jobs"]], [job])
        detail = (await self.api("workRead", args("detail", "yuki", job=job)))["job"]
        self.assertEqual((detail["due"], detail["repeatDays"], detail["source"]), (start * 1000, 7, "arxiv"))
        self.assertEqual(detail["actors"], ["yuki", "kuro"])
        self.assertEqual(detail["reasoning_effort"], effort)
        self.assertTrue(detail["events"] and detail["steps"])
        for action, state in (("pause", "paused"), ("resume", "queued"), ("cancel", "cancelled")):
            if action == "cancel":
                task = asyncio.create_task(asyncio.Event().wait())
                self.work.active[(job, 0)] = task
            await self.api("workWrite", args(action, job=job), write=True)
            self.assertEqual(self.journal.job(job)["state"], state)
        await asyncio.gather(task, return_exceptions=True)
        self.assertTrue(self.work.active.pop((job, 0)).cancelled())
        await self.api("workWrite", args("resume", job=job), write=True, status=409)

    async def test_scope_and_contract_fail_closed(self):
        job = await self.create()
        await self.api("workRead", args("detail", "yuki", job=job), status=400)
        await self.api("workRead", args("receipt", "yuki", operation=job), status=400)
        await self.api("workRead", args("pause", job=job), status=400)
        defaults = dict(actors=["kuro"], mode="research", topic="")
        for fields in (dict(actors=["yuki"]), dict(actors=["kuro", "fake"]), dict(actors=["kuro", "kuro"]),
                       dict(mode="group"), dict(repeatDays=1, speak=True), dict(startAt=1.5),
                       dict(operation=uuid4().hex), dict(reasoning_effort={"yuki": "low"})):
            await self.api("workWrite", args("create", **{**defaults, **fields}), write=True, status=400)
        for body in (args("detail", job=job), args("cancel", "yuki", job=job), args("options"),
                     args("create", "yuki", parent=job, topic="test", mode="discuss", actors=["yuki"]),
                     dict(args("pauseAgent", paused=True), payload={"actor": "yuki", "paused": True})):
            await self.api("workWrite", body, write=True, status=400)
        self.assertEqual(self.journal.job(job)["state"], "queued")
        self.assertEqual(len(self.journal.overview()["jobs"]), 1)
        self.assertEqual(self.desktop.paused, set())

    async def test_followup_publication_read_requires_membership_at_each_handoff(self):
        async def publish(mode, parent=None, actor="kuro"):
            job = await self.create(actor, mode, **({"parent": parent} if parent else {}))
            for step in self.journal.steps(job):
                data = {"plan":dict(query="climate"), "read":dict(items=[dict(
                    label="S1.1", ref="paper-1", title="Oceans", level="abstract")]),
                    "write":dict(text="A note")}[step["phase"]]
                current = self.journal.claim(job, step)
                self.journal.finish(current, data, "base")
            self.journal.complete(self.journal.job(job), [])
            return job

        first = await publish("research")
        child = await publish("discuss", first)
        grandchild = await publish("discuss", child)
        await publish("discuss")
        result = await self.api("workRead", args("library", kind="research"))
        self.assertEqual([r["job"] for r in result["rows"]], [grandchild, child, first])
        self.assertEqual(len({r["topic"] for r in result["rows"]}), 3)
        for key, parent in [(first, None), (child, first), (grandchild, child)]:
            revision = await self.api("workRead", args("revision", job=key))
            self.assertEqual(revision["comparisonParent"], parent)
        await self.api("workRead", args("revision", "yuki", job=first), status=400)
        # A native handoff from Kuro to Yuki is not permission to browse its parent.
        hidden = uuid4().hex
        self.journal.execute(dict(action="create", mode="research", operation=hidden, actors=["yuki"],
                                  parent=first, topic="Follow-up"), {"kuro","yuki"}, {})
        revision = await self.api("workRead", args("revision", "yuki", job=hidden))
        self.assertIsNone(revision["comparisonParent"])
        self.assertNotIn(first, str(revision))

    async def test_agent_controls_growth_published_result_and_seen(self):
        for flag in (True, False):
            await self.api("workWrite", args("pauseAgent", "yuki", paused=flag), write=True)
            options = await self.api("workRead", args("options"))
            self.assertEqual("yuki" in self.desktop.paused, flag)
            self.assertEqual([r["id"] for r in options["actors"] if r["paused"]], ["yuki"] if flag else [])
        with patch.object(self.desktop, "restart", new_callable=AsyncMock) as restart:
            request = fixture.uid()
            for _ in range(2):
                await self.api("workWrite", args("restartAgent", "yuki"), request=request)
            restart.assert_awaited_once_with("qt", "yuki", UUID(request).hex)
        job = await self.create(evolve=True)
        step = self.journal.claim(job, self.journal.step(job, 0))
        growth = dict(traits=dict(interest="測試", style="concise", view="hypothesis"), reason="reason")
        self.journal.finish(step, dict(text="draft", speech="reading", takeaway="result", growth=growth), "base")
        self.journal.complete(self.journal.job(job), [])
        self.assertEqual((await self.api("workRead", args("highlight")))["highlight"]["id"], job)
        self.assertIsNone((await self.api("workRead", args("highlight", "yuki")))["highlight"])
        other = await self.create("yuki")
        second = self.journal.claim(other, self.journal.step(other, 0))
        self.journal.finish(second, dict(text="other", takeaway="yuki"), "base-yuki")
        self.journal.complete(self.journal.job(other), [])
        self.assertEqual(self.journal.highlight()["id"], other)
        self.assertEqual((await self.api("workRead", args("highlight")))["highlight"]["id"], job)
        self.assertEqual((await self.api("workRead", args("profile")))["current"]["version"], 1)
        await self.api("workWrite", args("restore", version=0, expected=0), write=True, status=409)
        self.assertEqual((await self.api("workWrite", args("restore", version=0, expected=1), write=True))["version"], 2)
        await self.api("workWrite", args("seen", job=job), write=True)
        self.assertFalse(self.journal.job(job)["unread"])
        await self.api("workWrite", args("readAloud", job=job, step=0), write=True)
        self.assertEqual(self.journal.step(job, 1)["phase"], "speak")

    async def test_group_followup_and_unknown_retry_are_explicit(self):
        command = dict(mode="group", actors=["kuro", "yuki"], topic="討論")
        job = (await self.api("workWrite", args("create", **command), write=True))["job"]
        follow = args("create", parent=job, **command)
        await self.api("workWrite", follow, write=True, status=409)
        for seq in range(2):
            step = self.journal.claim(job, self.journal.step(job, seq))
            self.journal.finish(step, dict(text="reply"), "base")
        self.journal.complete(self.journal.job(job), [])
        child = (await self.api("workWrite", follow, write=True))["job"]
        await self.api("workWrite", follow, write=True, status=409)
        self.assertTrue((await self.api("workRead", args("detail", job=child)))["job"]["dialogue"])
        step = self.journal.claim(child, self.journal.step(child, 0))
        self.journal.finish(step, {}, "base", error="model_result_unknown", unknown=True)
        await self.api("workWrite", args("resume", job=child), write=True, status=409)
        self.assertEqual(self.journal.step(child, 0)["state"], "unknown")
        await self.api("workWrite", args("resume", job=child, retryUnknown=True), write=True)
        self.assertEqual(self.journal.step(child, 0)["state"], "queued")

    async def test_voice_task_settings_validated_after_device_and_only_when_present(self):
        from open_llm_vtuber.agent_workspace import web_speech
        job = await self.create()
        command = dict(action="settings", device="desktop")
        with patch.object(web_speech, "validate_task_settings", wraps=web_speech.validate_task_settings) as validate:
            await self.api("voice", dict(command, device="other", watched_tasks=[job]), write=True, status=400)
            await self.api("voice", dict(action="settings", mode="study"), write=True, qt=True)
            await self.api("voice", dict(action="status"))
            validate.assert_not_called()
            supplied = dict(command, urgent_tasks=[job])
            result = await self.api("voice", supplied, write=True)
            validate.assert_called_once_with(self.g, supplied)
            self.assertEqual(result["urgent_tasks"], [job])
            await self.api("voice", dict(command, urgent_tasks=[], watched_tasks=[uuid4().hex]), write=True, status=409)
            self.assertEqual((await self.api("voice"))["urgent_tasks"], [job])
            result = await self.api("voice", dict(action="settings", watched_tasks=[job], urgent_tasks=[]),
                                    write=True, qt=True)
            self.assertEqual(result["watched_tasks"], [job])
            self.assertEqual(result["mode"], "study")

    async def test_resolve_staged_media_once_keep_web_source(self):
        from open_llm_vtuber.agent_workspace import web_media
        sample = b"isolated text"
        upload = await self.api("mediaWrite", args("begin", name="test.txt", mime="text/plain",
                                purpose="attachment", size=len(sample)), write=True)
        key = upload["id"]
        await self.api("mediaWrite", args("chunk", id=key, offset=0, data=base64.b64encode(sample).decode()),
                       write=True)
        request = fixture.uid()
        body = dict(actor="kuro", message="", media=[key])
        with patch.object(web_media, "resolve", wraps=web_media.resolve) as resolve:
            for invalid in (dict(source="qt"), dict(files=[]), dict(review=True), dict(media=[key, key]),
                            dict(media=[{}]), dict(audio="x"), dict(reasoning_effort="high")):
                await self.api("send", {**body, **invalid}, write=True, status=400)
            await self.api("send", body, qt=True, write=True, status=400)
            resolve.assert_not_awaited()
            sent = await self.api("send", body, request=request)
            done = await self.finish(sent)
            self.assertEqual(done["source"], "web")
            self.assertEqual((await self.api("send", body, request=request))["id"], sent["id"])
            await self.api("send", dict(body, media=[uuid4().hex]), request=request, status=409)
            resolve.assert_awaited_once_with(self.g, "kuro", [key], request)
        self.assertEqual(len(self.calls), 1)
        self.assertIn("isolated text", str(self.calls))
        self.assertNotIn("isolated text", str(self.qt.events))
        self.assertEqual(self.host.client_connections["pet"].events, [])

    async def folder(self, *histories):
        data = await self.api("archiveWrite", args("create", revision=0, name="研究"), write=True)
        for history in histories:
            data = await self.api("archiveWrite", args("move", folderId=data["folderId"],
                                  revision=data["revision"], historyUid=history), write=True)
        return dict(action="upgrade", actor="kuro", folderId=data["folderId"], revision=data["revision"])

    async def test_archive_revision_actor_guards_upgrade_and_unclassify(self):
        history = self.kuro.history_uid
        upgrade = await self.folder()
        key = upgrade["folderId"]
        await self.api("projectUpdate", upgrade, write=True, status=409)
        await self.api("archiveWrite", args("list"), write=True, status=400)
        await self.api("archiveRead", args("remove", revision=1, name="研究", folderId=key), status=400)
        await self.api("archiveWrite", args("create", revision=1, name="研究"), write=True, status=409)
        await self.api("archiveWrite", args("move", revision=1, folderId=key, historyUid=self.yuki.history_uid),
                       write=True, status=400)
        move = args("move", revision=1, folderId=key, historyUid=history)
        self.g.refreshing.add("kuro")
        await self.api("archiveWrite", move, write=True, status=409)
        self.g.refreshing.clear()
        await self.api("archiveWrite", move, write=True)
        self.assertEqual((await self.api("archiveRead", args("list", "yuki")))["folders"], [])
        await self.api("projectUpdate", upgrade, write=True, status=409)
        data = await self.api("archiveWrite", args("rename", revision=2, name="新名稱", folderId=key), write=True)
        self.assertEqual(data["assignments"], {history: key})
        upgrade["revision"] = 3
        for invalid in ({"actor": "yuki"}, {"name": "其他"}, {"actor": ""}):
            await self.api("projectUpdate", dict(upgrade, patch=invalid), write=True, status=400)
        self.assertFalse(self.g.projects.definitions())
        request = fixture.uid()
        upgrade["patch"] = dict(instructions="binding", name="新名稱", actor="kuro")
        result = await self.api("projectUpdate", upgrade, request=request)
        self.assertEqual(result, await self.api("projectUpdate", upgrade, request=request))
        self.assertEqual(result["histories"], [history])
        self.assertEqual(result["project"]["instructions"], "binding")
        await self.api("projectUpdate", upgrade, write=True, status=409)
        self.assertEqual(len(self.g.projects.definitions()), 1)
        data = await self.api("archiveWrite", args("move", revision=3, folderId="", historyUid=history), write=True)
        self.assertEqual(data["assignments"], {})
        await self.api("archiveWrite", args("remove", revision=4, folderId=key, name="研究"), write=True, status=409)
        await self.api("archiveWrite", args("remove", revision=4, folderId=key, name="新名稱"), write=True)
        self.assertEqual((await self.api("archiveRead", args("list")))["folders"], [])
        self.assertEqual((await self.api("get", dict(actor="kuro", history=history)))["project"], result["project"]["id"])

    async def test_upgrade_rolls_back_partial_binding_retires_only_created_project(self):
        unrelated = await self.project(name="研究")
        histories = [self.kuro.history_uid, chat_history_manager.create_new_history("kuro")]
        upgrade = await self.folder(*histories)
        before = await self.api("archiveRead", args("list"))
        self.g.store.bind("kuro", histories[0], "")
        self.g.store.bind("yuki", self.yuki.history_uid, unrelated["id"])
        original = self.g.store.bind

        def fail_second(actor, history, key):
            if bind.call_count == 2:
                raise sqlite3.OperationalError("isolated failure")
            original(actor, history, key)

        request = fixture.uid()
        with patch.object(self.g.store, "bind", side_effect=fail_second) as bind:
            for _ in range(2):
                result = await self.api("projectUpdate", upgrade, request=request, status=409)
                self.assertEqual(result, {"error": "CONFLICT"})
            self.assertEqual(bind.call_count, 2)
        self.assertEqual(self.g.store.bindings("kuro"), {histories[0]: ""})
        self.assertEqual(self.g.store.bindings("yuki"), {self.yuki.history_uid: unrelated["id"]})
        self.assertEqual((await self.api("projects"))["projects"], [unrelated])
        self.assertEqual(await self.api("archiveRead", args("list")), before)
        for history in histories:
            self.assertEqual((await self.api("get", dict(actor="kuro", history=history)))["timeline"], [])

    async def test_upgrade_unknown_preserves_revised_or_already_bound_project(self):
        history = self.kuro.history_uid
        upgrade = await self.folder(history)
        original = self.g.store.bind
        created = []

        def fail(actor, uid, key):
            created.append(key)
            if len(created) == 1:
                self.g.projects.write(key, {"instructions": "changed externally"}, 1)
            else:
                original(actor, uid, key)
                self.g.store.db.commit()  # simulate a lost acknowledgement of commit
            raise sqlite3.OperationalError("isolated failure")

        with patch.object(self.g.store, "bind", side_effect=fail):
            for _ in range(2):
                request = fixture.uid()
                for _ in range(2):
                    result = await self.api("projectUpdate", upgrade, request=request, status=409)
                    self.assertEqual(result, {"error": "UNKNOWN"})
        self.assertEqual(len(created), 2)
        self.assertEqual(self.g.projects.read(created[0])["instructions"], "changed externally")
        self.assertEqual(self.g.projects.read(created[1])["revision"], 1)
        self.assertEqual(self.g.store.bindings("kuro"), {history: created[1]})
        self.assertEqual((await self.api("archiveRead", args("list")))["assignments"], {history: upgrade["folderId"]})

    async def test_delete_checks_qt_binding_confirmation_owner_and_tombstones_turn(self):
        key = (await self.project())["id"]
        request = fixture.uid()
        send = dict(actor="kuro", message="isolated", project=key)
        turn = await self.finish(await self.api("send", send, request=request))
        history = turn["history"]
        await self.folder(history)
        pref = ("conversation", "kuro", history)
        self.g.store.put(pref, {"style": "temporary"})
        body = dict(history=history, project=key, confirmed=True)
        erase = args("deleteHistory", **body)
        await self.api("archiveWrite", args("deleteHistory", "yuki", **body), write=True, status=400)
        await self.api("archiveWrite", args("deleteHistory", **dict(body, confirmed=1)), write=True, status=400)
        await self.api("archiveWrite", args("deleteHistory", **dict(body, project="")), write=True, status=409)
        await self.api("archiveWrite", args("deleteHistory", history=self.kuro.history_uid, project="", confirmed=True),
                       write=True, status=409)
        self.g.refreshing.add("kuro")
        await self.api("archiveWrite", erase, write=True, status=409)
        self.g.refreshing.clear()
        with patch.object(chat_history_manager, "delete_history", return_value=False):
            self.assertEqual(await self.api("archiveWrite", erase, write=True, status=409), {"error": "UNKNOWN"})
        self.assertEqual(self.g.store.bindings("kuro")[history], key)
        self.assertTrue(self.g.store.read(pref))
        self.assertIn(history, (await self.api("archiveRead", args("list")))["assignments"])
        deletion = fixture.uid()
        with patch.object(chat_history_manager, "delete_history", wraps=chat_history_manager.delete_history) as owner:
            for _ in range(2):
                self.assertTrue((await self.api("archiveWrite", erase, request=deletion))["deleted"])
            owner.assert_called_once()
            self.assertEqual(owner.call_args.args, ("kuro", history))
            self.assertTrue(owner.call_args.kwargs["expected_source"])
        self.assertNotIn(history, self.g.store.bindings("kuro"))
        self.assertFalse(self.g.store.read(pref))
        self.assertNotIn(history, (await self.api("archiveRead", args("list")))["assignments"])
        await self.api("get", dict(actor="kuro", history=history), status=400)
        self.assertEqual(await self.api("send", send, request=request, status=409), {"error": "UNKNOWN"})
        self.assertFalse(self.g.store.turns("kuro", history))
        self.assertEqual(len(self.calls), 1)

    async def test_qt_replay_preserves_original_project(self):
        for actor, client in (("kuro","qt"), ("yuki","peer")):
            uid = chat_history_manager.create_new_history(actor)
            self.g.store.bind(actor,uid,"fixture-project")
            other = chat_history_manager.create_new_history(actor)
            ctx = self.host.client_contexts[client]
            body = dict(self.host._history_identity(ctx), client_uid=client, confirmed=True,
                        type="delete-history", history_uid=uid, expected_history_uid=ctx.history_uid or "",
                        request_id=fixture.uid())
            ws = fixture.Socket()
            for target in (uid,uid,other):
                self.host._history_replies.clear()
                await self.host._handle_fenced_history(ws,client,dict(body,history_uid=target))
                self.assertEqual(bool(ws.events[-1].get("success")), target==uid)
            self.assertIn(other,[x["uid"] for x in chat_history_manager.get_history_list(actor)])

    async def test_qt_sql_failure_retries_same_request(self):
        db = self.g.store.db
        for actor, client in (("kuro","qt"),("yuki","peer")):
            uid = chat_history_manager.create_new_history(actor)
            self.g.store.bind(actor,uid,"fixture")
            ctx = self.host.client_contexts[client]
            body = dict(self.host._history_identity(ctx),client_uid=client,confirmed=True,
                        type="delete-history",history_uid=uid,expected_history_uid=ctx.history_uid or "",
                        request_id=fixture.uid())
            ws = fixture.Socket()
            db.execute("CREATE TEMP TRIGGER interrupt BEFORE DELETE ON bindings BEGIN SELECT raise(abort,'fixture'); END")
            await self.host._handle_fenced_history(ws,client,body)
            self.assertEqual(ws.events[-1]["type"],"history-error")
            db.execute("DROP TRIGGER interrupt")
            with patch.object(chat_history_manager,"delete_history",side_effect=AssertionError):
                await self.host._handle_fenced_history(ws,client,body)
            self.assertTrue(ws.events[-1]["success"])
            self.assertNotIn(uid,self.g.store.bindings(actor))

    async def test_prepared_conflict_releases_only_proven_uncommitted_erasure(self):
        from open_llm_vtuber.agent_workspace.web_archive import resume_links
        from open_llm_vtuber.agent_workspace.records import WorkError
        owner = chat_history_manager.delete_history
        for fresh in (True, False):
            uid = chat_history_manager.create_new_history("kuro")
            self.g.store.bind("kuro", uid, "original")
            payload = dict(op="ai.archiveWrite", id=fixture.uid(),
                           args=args("deleteHistory", history=uid, confirmed=True, project="original"))

            def edit(actor, history, **kwargs):
                chat_history_manager.store_message(actor, history, "human", "changed")
                return owner(actor, history, **kwargs)

            if not fresh:
                with patch.object(chat_history_manager, "delete_history", side_effect=OSError):
                    with self.assertRaises(OSError):
                        await self.g.call(payload)
            with patch.object(chat_history_manager, "delete_history", side_effect=edit) as delete:
                with self.assertRaisesRegex(WorkError, "CONFLICT"):
                    await self.g.call(payload)
                resume_links(self.g)
                if fresh:
                    with self.assertRaisesRegex(WorkError, "CONFLICT"):
                        await self.g.call(payload)
                delete.assert_called_once()
            self.assertEqual(self.g.store.erasing(payload["id"]) is None, fresh)
            self.assertEqual(self.g.store.bindings("kuro")[uid], "original")
            self.assertEqual(chat_history_manager.get_history("kuro", uid, strict=True)[0]["content"], "changed")
            if fresh:
                self.assertTrue((await self.g.call(dict(payload, id=fixture.uid())))["deleted"])

    async def test_erasure_resume_after_unlink(self):
        for actor in ("kuro", "yuki"):
            history = chat_history_manager.create_new_history(actor)
            stop = fixture.uid()
            self.g.store.claim(stop, "sig", "ai.stop", actor, "")
            self.g.store.save(stop, dict(history=history, text="private"))
            payload = dict(op="ai.archiveWrite", id=fixture.uid(),
                           args=args("deleteHistory", actor, history=history, confirmed=True, project=""))
            with patch.object(chat_history_manager, "reconcile_deleted", side_effect=OSError):
                with self.assertRaises(OSError):
                    await self.g.call(payload)
            with patch.object(chat_history_manager, "delete_history", side_effect=AssertionError):
                for _ in range(2):
                    self.assertTrue((await self.g.call(payload))["deleted"])
            self.assertEqual(tuple(self.g.store.db.execute("SELECT result,state FROM requests WHERE id=?", (stop,)).fetchone()),
                             (None,"deleted"))
            self.assertIsNone(self.g.store.erasing(payload["id"]))

    async def test_qt_classification_conflict_preserves_newer_revision(self):
        from kuro_launcher.history_projects import history_projects
        history = chat_history_manager.create_new_history("kuro")
        upgrade = await self.folder(history)
        write = self.g.projects.write

        def create_with_qt_edit(key, *values, **kwargs):
            result = write(key, *values, **kwargs)
            if not key:
                history_projects(self.root, "kuro", dict(action="rename", revision=2,
                                 folderId=upgrade["folderId"], name="由桌面改名"))
            return result

        with patch.object(self.g.projects, "write", side_effect=create_with_qt_edit):
            await self.api("projectUpdate", upgrade, write=True, status=409)
        self.assertFalse(self.g.projects.definitions())
        self.assertFalse(self.g.store.bindings("kuro"))
        owner = chat_history_manager.delete_history

        def delete_with_qt_edit(actor, uid, **kwargs):
            history_projects(self.root, actor, dict(action="create", revision=3, name="新增"))
            return owner(actor, uid, **kwargs)

        with patch.object(chat_history_manager, "delete_history", side_effect=delete_with_qt_edit):
            result = await self.api("archiveWrite", args("deleteHistory", history=history, project="", confirmed=True),
                                    write=True)
        self.assertTrue(result["deleted"])
        self.assertEqual(result["folderError"], "FOLDER_CLEANUP_UNCONFIRMED")
        self.assertTrue(self.work.wake.is_set())
        owner_cycle = asyncio.create_task(self.work._drive())
        try:
            for _ in range(50):
                if not self.g.store.db.execute("SELECT 1 FROM erasures").fetchone():
                    break
                await asyncio.sleep(.01)
            self.assertFalse(self.g.store.db.execute("SELECT 1 FROM erasures").fetchone())
            self.assertNotIn(history, (await self.api("archiveRead", args("list")))["assignments"])
        finally:
            owner_cycle.cancel()
            await asyncio.gather(owner_cycle,return_exceptions=True)
        remaining = await self.api("archiveRead", args("list"))
        self.assertEqual([f["name"] for f in remaining["folders"]], ["由桌面改名", "新增"])

    async def test_repeating_schedule_uses_the_original_successor(self):
        start = int(time.time()) + 3600
        job = await self.create(mode="research", startAt=start, repeatDays=2)
        self.journal.complete(self.journal.job(job), [], quiet=True)
        detail = (await self.api("workRead", args("detail", job=job)))["job"]
        self.assertEqual(detail["outcome"], "unchanged")
        successor = (await self.api("workRead", args("detail", job=detail["nextJob"])))["job"]
        self.assertEqual(successor["series"], job)
        self.assertEqual(successor["due"], (start + 2 * 86400) * 1000)
        self.assertFalse(successor["speak"])

    async def test_sibling_gateway_loopback_and_signed_qt_share_work_and_archive(self):
        import json
        import os
        from pathlib import Path
        import shutil
        import socket
        import subprocess

        import uvicorn
        from kuro_launcher import tool_review
        from kuro_launcher.history_projects import history_projects

        entry = Path(__file__).resolve().parents[2] / "lululab-site/gateway/desktop.mjs"
        node = shutil.which("node")
        if not node or not entry.is_file():
            self.skipTest("Requires the sibling private Gateway and Node")

        async def qt(command):
            rid = uuid4().hex
            with patch.object(tool_review, "_signer", None), patch.dict(os.environ, {
                tool_review.VERIFY_ENV: tool_review.launcher_verifier()
            }):
                signature = tool_review.sign_workspace("qt", rid, command)
                payload = dict(request_id=rid, signature=signature, command=command)
                before = len(self.qt.events)
                await self.work.command(self.qt, "qt", dict(payload, command=dict(command, action="cancel")))
                self.assertEqual(len(self.qt.events), before)
                await self.work.command(self.qt, "qt", payload)
            reply = self.qt.events[-1]
            self.assertEqual((reply["type"], reply["request_id"]), ("agent-work-result", rid))
            return reply["result"]

        history = chat_history_manager.create_new_history("kuro")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
            server = uvicorn.Server(uvicorn.Config(self.app, lifespan="off", log_config=None, access_log=False))
            worker = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                for _ in range(200):
                    if server.started:
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(server.started)
                script = """
                    const {desktop} = await import(process.argv[1]);
                    const call = (op,args,id) => desktop({op,args,...(id ? {id,confirm:true}: {})},
                        (_,options) => fetch('http://127.0.0.1:'+process.argv[2]+'/launcher/workspace',options));
                    const actor='kuro', history=process.argv[3], id=crypto.randomUUID();
                    const create={actor,action:'create',payload:{
                        mode:'research',actors:[actor,'yuki'],topic:'test',startAt:Math.floor(Date.now()/1000)+7200,
                        source:'auto',repeatDays:1,reasoning_effort:{kuro:'high'}
                    }};
                    const {job}=await call('ai.workWrite',create,id);
                    if ((await call('ai.workWrite',create,id)).job!==job) throw Error('DUPLICATE');
                    const ticket=await call('ai.workRead',{actor,action:'receipt',payload:{operation:id}});
                    if (ticket.receipt.job!==job || !ticket.found) throw Error('RECEIPT');
                    const folder=await call('ai.archiveWrite',{actor,action:'create',payload:{
                        name:'Folder',revision:0}},crypto.randomUUID());
                    const folderId=folder.folderId;
                    const moved=await call('ai.archiveWrite',{actor,action:'move',payload:{
                        folderId,historyUid:history,revision:folder.revision}},crypto.randomUUID());
                    const {project}=await call('ai.projectUpdate',{actor,action:'upgrade',folderId,
                        revision:moved.revision},crypto.randomUUID());
                    if((await call('ai.get',{actor,history})).project!==project.id) throw Error('BIND');
                    console.log(JSON.stringify({job,folderId,project:project.id}));
                """
                env = {k: os.environ[k] for k in ("SystemRoot", "LOCALAPPDATA", "PATH", "TEMP", "TMP", "TMPDIR",
                                                 "PROJECT_TEST_TEMP") if k in os.environ}
                env.update(SystemDrive="C:", ProgramData=r"C:\ProgramData")
                result = await asyncio.to_thread(subprocess.run, [node, "--input-type=module", "-e", script,
                    entry.as_uri(), str(port), history], capture_output=True, timeout=15, env=env,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
                ticket = json.loads(result.stdout)
                job = ticket["job"]
                self.assertEqual(len(self.journal.overview()["jobs"]), 1)
                self.assertEqual((await qt(dict(action="detail", job=job)))["job"]["actors"], ["kuro", "yuki"])
                op = uuid4().hex
                paused = await qt(dict(action="pause", job=job, operation=op))
                self.assertEqual(paused["state"], "paused")
                receipt = (await self.api("workRead", args("receipt", operation=op)))["receipt"]
                self.assertEqual((receipt["job"], receipt["state"]), (job, "paused"))
                await self.api("workWrite", args("resume", job=job), write=True)
                self.assertEqual((await qt(dict(action="detail", job=job)))["job"]["state"], "queued")
                self.assertEqual(history_projects(self.root, "kuro", {"action": "list"})["assignments"],
                                 {history: ticket["folderId"]})
                self.assertEqual(self.g.store.bindings("kuro"), {history: ticket["project"]})
            finally:
                server.should_exit = True
                await worker
