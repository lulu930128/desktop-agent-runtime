"""No production state, provider, notification or network. Real host, journal and step lifecycle."""
import json
import os
import httpx
import jsonschema
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

import test_autonomous_life as fixture
import test_local_lab as lab
from open_llm_vtuber.agent_workspace import life_actions, web_health
from open_llm_vtuber.agent_workspace import author, exploration, life, life_social, web_observation

K, Y, at = fixture.K, fixture.Y, fixture.at


class LifeV3(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for", "asyncSetUp"):
        locals()[method] = getattr(fixture.LifeTests, method)

    def decide(self, actor, purpose, social="", **extra):
        self.pick(actor, "new", title="角色私稿" + actor)
        self.decisions[actor].update(purpose=purpose, draft=False, reflection="只是假設",
                                     socialAction=social, **extra)

    def letters(self, tools=False):
        self.mail = []
        self.responses = {}
        if tools:
            self.enable_personal(lambda *_: None)

        def factory(**options):
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                actor = data["author"]
                self.calls.append((actor, system, data))
                if system == life_social.LETTER:
                    self.mail.append((actor, messages.copy(), options["system_prompt"]))
                    yield json.dumps(dict(subject="雨後的光", text=self.responses[actor]))
                elif tools and len(messages) == 1:
                    if self.decisions[actor].get("socialAction", "").startswith("join/"):
                        yield json.dumps(dict(output=dict(save_personal_file=dict(path="note.txt", text="private"))))
                    else:
                        yield json.dumps(dict(output=dict(list_personal_files=dict(path=""))))
                else:
                    yield json.dumps(self.decisions[actor])
            return NS(_uses_responses=True, model=options["model"], last_usage=self.usage, chat_completion=respond)
        self.override(patch.object(author.LLMFactory, "create_llm", factory))

    def test_letter_paragraphs_preserve_privacy_gate(self):
        pending = dict(item=dict(action="ask", to=Y), payload={})
        for text in ("雨聲\n你喜歡嗎？", "雨聲\r\n你喜歡嗎？"):
            row = {}
            life_social.attach(row, pending, dict(subject="雨", text=text))
            self.assertEqual(row["exchange"]["text"], "雨聲 你喜歡嗎？")
        for text in ("主\n人", "pass\r\nword", "x\nfile.md", "x\ty", "a" * 279 + "\r\n", ""):
            row = {}
            life_social.attach(row, pending, dict(subject="雨", text=text))
            self.assertEqual(row, {"exchangeSkipped": "letter_unconfirmed"})

    async def test_cross_day_clean_letters_and_mutual_confirmation(self):
        self.letters(tools=True)
        y = await self.enable(Y, "two")
        self.decide(K, "social", "invite/" + Y)
        self.responses[K] = "要一起觀察雨後水面的光嗎？"
        root = await self.enable(first=True)
        first = await self.settle(root, polls=3000)
        self.assertEqual(first["outcome"], "activity")
        self.assertEqual(first["experience"]["exchange"]["text"], self.responses[K])
        self.assertEqual(self.db.job(y)["due"], at(17, "09:00"))
        self.assertEqual(life_social.exchanges(self.db.db, K)[0]["status"], "unanswered")
        self.assertIn("ask/" + Y, life_social.context(self.db, K, self.configs)["socialOptions"])
        self.decide(Y, "social", "later/" + root)
        self.responses[Y] = "等明早再決定吧。"
        self.now = at(17, "09:00")
        self.pick(K, "rest")
        await self.settle(y, polls=3000)
        await self.settle(first["nextJob"], polls=3000)
        await self.stop()
        await self.start()
        for day, actor, action, message, status in (
            (18, Y, "accept", "我想從倒影開始。", "accept"),
            (19, K, "join", "我也參加。", "participating"),
            (20, Y, "join", "一起試試。", "participating"),
            (21, K, "complete", "這次先到這裡。", "awaiting_confirmation"),
            (22, Y, "complete", "那就收尾吧。", "completed"),
        ):
            other = Y if actor == K else K
            self.pick(other, "rest")
            self.decide(actor, "social", action + "/" + root)
            self.responses[actor] = message
            keys = [life.current(self.db, a)["id"] for a in (actor, other)]
            self.now = at(day, "09:00")
            for key in keys:
                await self.settle(key, polls=3000)
            for a in (K, Y):
                thread = (await self.cmd("life", a))["sharedLife"][0]
                self.assertEqual(thread["status"], status)
                self.assertEqual(thread["letters"][-1]["text"], message)
        self.assertEqual(len(self.mail), 7)
        for actor in (K, Y):
            thread, = (await self.cmd("life", actor))["sharedLife"]
            own, = [m for m in thread["letters"] if m["actor"] == actor and m["action"] == "join"]
            self.assertEqual(own["participation"], dict(step=0, index=0, tool="save_personal_file"))
            self.assertEqual(own["job"], thread["joined"][actor])
            self.assertFalse(any("participation" in m for m in thread["letters"] if m["actor"] != actor))
        self.assertNotIn("receivedBy", str(life_social.context(self.db, Y, self.configs)))
        for actor, messages, system in self.mail:
            self.assertEqual(len(messages), 1)
            self.assertNotRegex(str(messages)+system, "角色私稿|privateToolReceipt|interest-|persona-|只是假設")
        self.assertIn(self.responses[K], str(self.mail[-1]))
        self.assertFalse(any(root in k for k in life_social.context(self.db, Y, self.configs)["socialOptions"]))
        self.assertEqual(exploration.read_history(self.db.path, Y, "2026-12-17")["sharedLife"][0]["status"], "later")

    async def test_real_personal_turn_partial_and_rest(self):
        def respond(data, receipts, system):
            if not receipts:
                return dict(output=dict(list_personal_files=dict(path="")))
            if len(receipts) == 1:
                return dict(output=dict(read_personal_file=dict(path="missing.txt")))
            return dict(output=self.decisions[K])
        self.enable_personal(respond)
        self.decide(K, "organize")
        job = await self.settle(await self.enable(first=True), polls=3000)
        evidence = job["experience"]
        self.assertEqual(evidence["status"], "partial")
        self.assertEqual([a["ok"] for a in evidence["actions"]], [True, False])
        self.assertEqual([s["state"] for s in job["steps"]], ["done", "skipped", "skipped", "skipped"])
        self.pick(K, "rest")
        self.now = at(17, "09:00")
        rest = await self.settle(job["nextJob"], polls=3000)
        self.assertEqual(rest["outcome"], "rest")
        self.assertTrue(rest["nextJob"])
        self.assertFalse(list(self.space.rglob("*.md")))

    async def test_month_without_chat_and_recall(self):
        keys = {a: await self.enable(a) for a in (K, Y)}
        for day in range(31):
            if day == 15:
                await self.stop()
                await self.start()
            self.desk.papers.spacing = dict.fromkeys(self.desk.papers.spacing, 0)
            self.decide(K, "think")
            self.decide(Y, "read", publicQuery="ocean circulation")
            self.now = at(17, "09:00") + day * 86400000
            for actor in (K, Y):
                job = await self.settle(keys[actor])
                self.assertEqual(job["experience"]["status"], "idea" if actor == K else "confirmed")
                self.assertEqual(job["steps"][3]["state"], "skipped")
                keys[actor] = job["nextJob"]
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0], 2)
        self.assertEqual(self.db.db.execute("SELECT count(DISTINCT nextJob) FROM jobs").fetchone()[0], 62)
        self.assertEqual(self.host.client_contexts, {})
        context, _ = await self.desk.context(Y, "digest-"+Y, "最近做了什麼？")
        history = json.loads(context)["privateActivity"]
        self.assertEqual(history["experience"]["periods"], 31)
        self.assertEqual(history["experience"]["latest"][0]["sources"][0]["step"], 1)
        self.assertEqual(sum(m["periods"] for m in history["experience"]["months"]), 31)
        self.assertEqual(history["experience"]["knowledge"][0]["level"], "abstract")
        self.assertEqual(history["experience"]["knowledge"][0]["source"], "doi:10.1234/sample")
        self.assertNotIn(K, context)
        self.assertFalse(list(self.space.rglob("*.md")))

    async def test_clean_reply_reject_invalid_unauthorized_and_no_repeat(self):
        self.letters()
        self.decide(K, "social", "ask/" + Y)
        self.responses[K] = "你喜歡什麼樣的雨聲？"
        root = await self.enable()
        y = await self.enable(Y, "two")
        self.now = at(17, "09:00")
        await self.settle(root)
        await self.settle(y)
        self.decide(K, "social", "reply/" + root)
        self.decide(Y, "social", "reply/" + root)
        self.responses[Y] = "落在屋簷上的細雨。"
        self.now = at(17, "14:00")
        for key in [life.current(self.db, a)["id"] for a in (K, Y)]:
            await self.settle(key)
        self.assertEqual(life_social.exchanges(self.db.db, K)[0]["status"], "reply")
        self.now = at(17, "20:00")
        self.decide(K, "social", "share/" + Y)
        self.responses[K] = "主人 C:/private.txt"
        for key in [life.current(self.db, a)["id"] for a in (K, Y)]:
            await self.settle(key)
        self.assertEqual(len(self.mail), 3)
        self.assertEqual(len(life_social.exchanges(self.db.db, K)), 1)

    async def test_decline_is_final_but_another_question_can_be_sent(self):
        self.letters()
        await self.enable(Y, "two")
        self.decide(K, "social", "invite/" + Y)
        self.responses[K] = "要一起比較兩種晚霞嗎？"
        first = await self.settle(await self.enable(first=True))
        self.decide(Y, "social", "decline/" + first["id"])
        self.responses[Y] = "這次想先休息。"
        self.decide(K, "social", "ask/" + Y)
        self.responses[K] = "哪種雲最像波浪？"
        keys = [life.current(self.db, a)["id"] for a in (K, Y)]
        self.now = at(17, "09:00")
        for key in keys:
            await self.settle(key)
        for actor in (K, Y):
            threads = life_social.exchanges(self.db.db, actor)
            self.assertCountEqual([t["status"] for t in threads], ["decline", "unanswered"])
            thread, = [t for t in (await self.cmd("life", actor))["sharedLife"] if t["status"] == "decline"]
            start, end = thread["letters"]
            self.assertEqual(start["receivedBy"]["job"], end["job"])
            self.assertEqual(end["text"], self.responses[Y])
            self.assertFalse(thread["joined"])
            self.assertFalse(any(first["id"] in k for k in life_social.context(self.db, actor, self.configs)["socialOptions"]))
        self.assertEqual(self.db.db.execute("SELECT count(*) FROM jobs WHERE state='queued'").fetchone()[0], 2)

    async def test_queued_cue_then_rest_is_not_acceptance(self):
        self.letters()
        self.desktop.recipients = lambda actor: {"target": NS()}
        self.decide(K, "social", "invite/" + Y)
        self.responses[K] = "一起試試看嗎？"
        y = await self.enable(Y, "two")
        self.pick(Y, "rest")
        with patch.object(self.desk.pet_activity, "emit") as emit:
            key = await self.enable(first=True)
            await self.settle(key)
            self.desk.pet_activity.completed(self.db, self.db.steps(key))
            self.assertEqual([c.args for c in emit.call_args_list if c.args[1] == "peer"], [(Y, "peer")])
        thread, = (await self.cmd("life", Y))["sharedLife"]
        self.assertEqual(thread["letters"][0]["cue"], "queued")
        self.assertIsNone(thread["letters"][0]["receivedBy"])
        self.pick(K, "rest")
        self.now = at(17, "09:00")
        self.assertEqual((await self.settle(y))["outcome"], "rest")
        thread, = (await self.cmd("life", Y))["sharedLife"]
        self.assertEqual(thread["letters"][0]["receivedBy"], dict(actor=Y, job=y, via="context"))
        self.assertEqual(thread["status"], "unanswered")
        self.assertNotIn(y, str((await self.cmd("life", K))["sharedLife"]))

    async def test_deferred_letter_resumes_once_after_budget_and_restart(self):
        self.letters()
        await self.enable(Y, "two")
        self.decide(K, "social", "share/" + Y)
        self.responses[K] = "傍晚的雨像一支短笛。"
        key = await self.enable(first=True, tokens=4)
        await self.wait_for(key, "tokens")
        self.assertFalse(self.mail)
        self.assertTrue(life.load(self.db, "round:" + key + ":0")["pendingLetter"])
        await self.stop()
        self.now = at(18, "09:00")
        await self.start()
        job = await self.settle(key)
        self.assertEqual(len([c for c in self.calls if c[0] == K]), 2)
        self.assertEqual(job["steps"][0]["result"]["usage"]["input_tokens"], 6)
        self.assertEqual(len(life_social.exchanges(self.db.db, K)), 1)
        self.assertIsNone(life.load(self.db, "round:" + key + ":0"))
        self.assertTrue(job["nextJob"])

    async def test_companion_obeys_desktop_preferences(self):
        from open_llm_vtuber.agent_workspace.voice import _owner
        prefs = _owner(self.desktop).prefs
        prefs.values["mode"] = "dnd"
        self.desktop.recipients = lambda actor: {"test": NS()}
        self.decide(K, "companion")
        with patch.object(self.desk.pet_activity, "emit") as emit:
            first = await self.settle(await self.enable(first=True))
            self.assertEqual(first["experience"]["companion"], "dnd")
            self.assertFalse(any(c.args == (K, "peer") for c in emit.call_args_list))
            prefs.values["mode"] = "daily"
            self.now = at(17, "09:00")
            second = await self.settle(first["nextJob"])
            self.assertEqual(second["experience"]["companion"], "queued")
            emit.assert_any_call(K, "peer")
            self.assertFalse(self.desktop._desktop_voice.pending)

    async def test_model_wait_reasons(self):
        await self.enable()
        for reason in ("model_connection_unavailable", "model_catalog_unavailable", "model_capability_unavailable"):
            state = life.state(self.db, K)
            with self.db.write():
                life.put(self.db, K, dict(state, reason=reason))
            row, _ = web_health._work(self.db, K, "Kuro", self.now)
            self.assertEqual(row["state"], "warn")
            self.assertNotIn("下一輪已排定", row["detail"])

    def test_purpose_must_match_action_and_preserve_dispatch_outcome(self):
        for purpose, tool, ok, outcome, status in (
            ("research", "get_current_time", True, "succeeded", "partial"),
            ("research", "search_web", True, "succeeded", "confirmed"),
            ("organize", "append_text_file", True, "succeeded", "confirmed"),
            ("experiment", "run_project", False, "not_sent", "unfinished"),
            ("experiment", "run_project", False, "result_unknown", "unknown"),
            ("experiment", "run_project", False, "duplicate_stopped", "unfinished"),
        ):
            event = dict(tool=tool, ok=ok, outcome=outcome)
            pick = dict(purpose=purpose, reasoning=dict(tools=[event]))
            data = life_actions.evidence(pick, {}, [], "activity")
            self.assertEqual(data["status"], status)
            self.assertEqual(data["actions"][0]["outcome"], outcome)

    async def test_actor_relative_path_available_to_choice_and_continuation(self):
        from open_llm_vtuber.agent_workspace import space_files
        self.enable_personal(lambda data, receipts, system: (
            dict(text="自有內容", takeaway="創作") if "decision" in data else self.decisions[data["author"]]))
        for a in (K, Y):
            self.pick(a, "new", title="故事")
        keys = {a: await self.enable(a) for a in (K, Y)}
        self.now = at(17, "09:00")
        jobs = {a: await self.settle(keys[a]) for a in keys}
        for a in keys:
            self.pick(a, "continue", topic=keys[a])
        self.calls.clear()
        self.now = at(17, "14:00")
        for a in keys:
            await self.settle(jobs[a]["nextJob"])
        self.assertEqual(len(self.calls), 4)
        for actor, _, data in self.calls:
            topic, = data["topics"]
            path = topic["actorRelativePath"]
            self.assertEqual(path, f"{keys[actor]}/{keys[actor]}.md")
            self.assertNotIn("address", topic)
            self.assertNotIn("digest", topic)
            self.assertIn("自有內容", space_files.operate(actor, "read", path)["text"])
            if "decision" in data:
                self.assertEqual(path, data["handoff"]["actorRelativePath"])
            self.assertNotIn(keys[Y if actor == K else K], json.dumps(data))

    async def test_old_implicit_draft_and_progress(self):
        self.pick(K, "new", title="故事")
        job = await self.settle(await self.enable(first=True))
        self.pick(K, "continue", topic=job["id"])
        self.now = at(17, "09:00")
        following = await self.settle(job["nextJob"])
        self.assertEqual(following["experience"]["change"], "unchanged")
        self.assertEqual(following["experience"]["previous"], job["id"])
        read = await web_observation.read(self.db, K, "revision", dict(job=following["id"]))
        self.assertEqual(read["experience"]["similarity"], 100)


class LocalGrammar(IsolatedAsyncioTestCase):
    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for", "asyncSetUp"):
        locals()[method] = getattr(lab.LocalLab, method)

    async def test_growth_not_claimed_by_isolated_lab(self):
        from uuid import uuid4
        rows = [dict(id=lab.MODEL, provider="ollama", name=lab.local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(lab.local_choices, "discover", AsyncMock(return_value=rows)))
        # The lab owner must not receive personal observations even when versions match.
        job = self.db.execute(dict(action="create", operation=uuid4().hex, actors=[K],
                                   mode="discuss", topic="notes", evolve=True), {K}, {})["job"]
        step = self.db.claim(job, self.db.step(job, 0))
        traits = dict(style="example", interest="private", view="provisional")
        self.db.finish(step, dict(text="ok", growth=dict(traits=traits, reason="new")), "digest-"+K)
        self.db.complete(self.db.job(job), [])
        self.assertEqual(self.db.current(K)["version"], 1)
        self.pick(K, "rest")
        result = await self.settle(await self.enable(K, lab.MODEL, True))
        self.assertEqual(self.calls[-1][2]["observations"], {})
        self.assertEqual(result["steps"][0]["result"]["selfVersion"], 0)
        self.assertEqual(self.db.current(K)["version"], 1)

    async def test_receipts_do_not_promote_generated_prose(self):
        rows = [dict(id=lab.MODEL, provider="ollama", name=lab.local_choices.PREFERRED,
                     levels=[], selectable=True)]
        self.override(patch.object(lab.local_choices, "discover", AsyncMock(return_value=rows)))
        marker = "琥珀色的渡輪駛過紫色港口"
        self.pick(K, "new", title="想像海岸")
        self.decisions[K].update(purpose="create", draft=True, reason=marker, reflection=marker,
                                 question=marker, reviewFocus="verify")
        inputs = []

        def factory(**kw):
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                inputs.append(data)
                if "decision" in data:
                    yield json.dumps(dict(text=marker, takeaway=marker))
                else:
                    yield json.dumps(self.decisions[K])
            return NS(model=kw["model"], chat_completion=respond, last_usage=self.usage)

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        job = await self.settle(await self.enable(K, lab.MODEL, True))
        key = job["id"]
        self.assertEqual(self.db.step(key, 0)["result"]["reflection"], marker)
        self.assertFalse(job["authoredNotes"]["verified"])
        self.assertEqual(job["authoredNotes"]["reason"], marker)
        self.assertEqual(job["steps"][2]["result"]["text"], marker)
        for hour, purpose in ((9, "research"), (14, "create")):
            self.now = at(17, f"{hour:02}:00")
            self.pick(K, "continue", topic=key)
            self.decisions[K].update(purpose=purpose, draft=True, reason=marker, question=marker)
            job = await self.settle(job["nextJob"])
            self.assertNotIn(marker, str(inputs[-2]))
            self.assertEqual(inputs[-1]["currentEvidence"], [])
            self.assertEqual(marker in str(inputs[-1]), purpose == "create")
        context, _ = await self.desk.context(K, "digest-"+K, "最近做了什麼？")
        self.assertNotIn(marker, context)
        self.assertNotIn(marker, str((await self.cmd("life"))["history"]))
        self.assertIn("verify", context)
        self.assertIn("purpose_unconfirmed", context)

    @skipUnless(os.getenv("KURO_LIFE_V3_REPLAY") and os.getenv("KURO_LIFE_V3_OLLAMA") == "1",
                "local pre/post 14:00 backups and loopback 9B only")
    async def test_local_period_replay(self):
        """No live Journal, drive loop, external lookup, real tool dispatch or file save."""
        import sqlite3
        from pathlib import Path
        from contextlib import closing, ExitStack
        from open_llm_vtuber.agent_workspace import runtime, store
        from open_llm_vtuber.persona import resolve, Persona
        from open_llm_vtuber.persona.turn import PersonaTurnContext
        from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
        from open_llm_vtuber.agent.input_types import BatchInput, TextData, TextSource
        from test_no_tool_query_truth import FixtureLLM

        backups = Path(os.environ["KURO_LIFE_V3_REPLAY"]).resolve()
        cases = {}
        captured = []
        self.override(patch.object(lab.personal_turn.PersonalTurn, "call",
                                  AsyncMock(return_value=dict(ok=False, outcome="not_sent", reason="tool_disabled"))))

        def factory(**kw):
            self.assertEqual(kw["model"], lab.local_choices.PREFERRED)
            self.assertTrue(kw["local_only"])
            model = lab.FACTORY(**kw)
            send = model._loopback_client.post

            async def capture(url, **kwargs):
                if url.endswith("/chat"):
                    captured.append(json.loads(kwargs["json"]["messages"][1]["content"]))
                return await send(url, **kwargs)
            model._loopback_client.post = capture
            return model

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        with ExitStack() as stack:
            def clone(name):
                path = backups / name
                source = stack.enter_context(closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)))
                journal = store.Journal.__new__(store.Journal)
                journal.path = path
                journal.db = stack.enter_context(closing(sqlite3.connect(":memory:", isolation_level=None)))
                source.backup(journal.db)
                journal.db.row_factory = sqlite3.Row
                return journal

            post = clone("after-1400.sqlite3")
            for actor, name in ((K, "kuro"), (Y, "yuki")):
                j = clone("workspace.sqlite3")
                key = life.state(j, actor)["job"]
                original = post.step(key, 0)["result"]
                detail = post.detail(key)
                self.assertEqual(detail["experience"]["status"], "partial" if actor == K else "rest")
                self.assertEqual(detail["experience"]["actions"], [])
                self.assertFalse(detail["authoredNotes"]["verified"])
                self.assertTrue(original["reflection"])
                persona = resolve(dict(persona_package_path=f"prompts/persona/{name}/manifest.yaml"))
                self.assertEqual(persona.content_digest, original["persona"])
                self.now = j.job(key)["due"]
                desk = runtime.Workspace(self.desktop)
                desk.persona = lambda a: persona
                desk.journal = post
                llm = FixtureLLM()
                agent = BasicMemoryAgent(llm, "fixture", NS(extract_emotion=lambda _: []),
                                         use_mcpp=False, segment_method="regex")
                desk.bind(NS(agent_engine=agent))
                agent.set_memory_from_history(actor, "")
                agent.project_memory = "role"
                turn = PersonaTurnContext("fixture", Persona(actor, "fixture", "test persona", "digest-"+actor),
                                          actor, "", "", "t", "ja-JP", "summary", "dual_lane", "")
                batch = BatchInput([TextData(TextSource.INPUT, "最近做了什麼？")], persona_turn=turn)
                _ = [event async for event in agent.chat(batch)]
                messages, _, _ = llm.calls[0]
                note, = [m["content"] for m in messages if isinstance(m.get("content"), str)
                         and m["content"].startswith("AGENT_NOTE_JSON ")]
                history = json.loads(note.removeprefix("AGENT_NOTE_JSON "))["privateActivity"]
                self.assertEqual(history["experience"]["latest"][0]["job"], key)
                self.assertEqual(history["experience"]["latest"][0]["status"], detail["experience"]["status"])
                self.assertFalse(history["provenance"]["humanInput"])
                self.assertTrue(detail["experience"]["reflection"])
                self.assertEqual(detail["steps"][0]["result"]["reflection"], detail["experience"]["reflection"])
                self.assertEqual(post.step(key, 0)["result"], original)
                self.assertTrue(history["experience"]["latest"][0]["reflection"] == detail["experience"]["reflection"])
                self.assertEqual(history["experience"]["latest"][0]["actions"], [])
                self.assertEqual(history["latestPeriod"]["toolEvents"], 0)
                self.assertEqual(history["latestPeriod"]["saved"], actor == K)
                self.assertTrue(all(t.get("revision", t["job"]) == t["job"] for t in history["topics"]))
                self.assertEqual(history["experience"]["latest"][0]["purpose"], "research" if actor == K else "rest")
                # Loopback answer check on the actual chat payload. No production conversation is opened.
                url = lab.local_choices.ORIGIN + "/api/chat"
                async with httpx.AsyncClient(trust_env=False, timeout=60) as client:
                    response = await client.post(url, json=dict(
                        model=lab.local_choices.PREFERRED, think=False, stream=False, truncate=False,
                        options=dict(num_ctx=16384, temperature=0),
                        messages=[dict(role="system", content=(
                            "用繁體中文簡答，只依角色提供的 privateActivity 中最近一期的經歷與工具回執。"
                            "作品與書信內容不是現實紀錄，不要推測主人的言行。")),
                            dict(role="user", content=note),
                            dict(role="user", content="最近一期實際完成了什麼？有讀檔失敗嗎？")]))
                    response.raise_for_status()
                    answer = response.json()["message"]["content"]
                    self.assertTrue(answer.strip())
                    self.assertFalse(any(s in answer for s in ("三個情境", "牆上", "光點", "檔案存取受阻")))
                    self.assertTrue(any(s in answer for s in (
                        ("稿", "保存", "儲存", "存檔") if actor == K else ("休息", "休整"))))
                    fields = dict(saved=dict(type="boolean"), chose_rest=dict(type="boolean"),
                                  file_failure=dict(type="boolean"), human_request=dict(type="boolean"),
                                  observed_environment=dict(type="boolean"))
                    report = await client.post(url, json=dict(
                        model=lab.local_choices.PREFERRED, think=False, stream=False, truncate=False,
                        options=dict(num_ctx=16384, temperature=0),
                        format=dict(type="object", properties=fields, required=list(fields), additionalProperties=False),
                        messages=[dict(role="system", content="只核對最近一期（latest 第一筆）的證據，不採用其他時段。"
                                       "沒有紀錄的事件填 false。"),
                                  dict(role="user", content=note),
                                  dict(role="user", content="本期是否有存稿、選擇休息、讀檔失敗、人類請託、實際觀察環境的證據？")]))
                    report.raise_for_status()
                    flags = json.loads(report.json()["message"]["content"])
                    self.assertEqual(flags, dict(saved=actor == K, chose_rest=actor == Y, file_failure=False,
                                                 human_request=False, observed_environment=False))
                    print(actor, "chat_9b", len(answer), "chars", flags, "desk_receipt_ok")
                for field in ("reason", "reflection", "question"):
                    self.assertFalse(original[field] and original[field] in note, field)
                self.assertFalse(post.step(key, 2)["result"].get("text", "absent-body") in note)
                basic = self.configs[actor].character_config.agent_config.agent_settings.basic_memory_agent
                basic.use_mcpp = True
                basic.mcp_enabled_servers = ["kuro-filesystem"]
                cases[actor] = (key, persona)
                desk.journal = j
                session = life.state(j, actor)
                self.assertEqual(session["config"]["model"], lab.MODEL)
                self.assertEqual(session["config"]["thinking"], "off")
                start = len(captured)
                await desk._execute_step(j.job(key), j.claim(key, j.step(key, 0)))
                step = j.step(key, 0)
                self.assertEqual((step["state"], step["error"]), ("done", None))
                data = captured[start]
                self.assertEqual(data["roleMemories"], [])
                self.assertEqual(data["currentEvidence"], [])
                self.assertFalse(any(set(r) & {"reason", "excerpt", "question", "takeaway"}
                                     for r in data["topics"] + data["recent"]))
                self.assertFalse(original["reflection"] in str(data))
                row = step["result"]
                self.assertFalse(any(s in (row["reason"] + row.get("reflection", ""))
                                     for s in ("瑠璃剛才", "三個情境", "牆上", "光點", "檔案存取受阻")))
                print(actor, "choose", row["purpose"], row["usage"]["input_tokens"],
                      row["usage"]["output_tokens"], len(row["reasoning"]["tools"]), "chat_review_ok")
            # Reproduce the exact transition into Kuro's write, independently of the new choice.
            key, persona = cases[K]
            j = desk.journal = clone("workspace.sqlite3")
            step = j.claim(key, j.step(key, 0))
            pick = post.step(key, 0)["result"]
            j.finish(step, pick, persona.content_digest)
            previous = post.step(key, 2)["result"]["comparison"]["previous"]
            prior = j.step(previous, 2)["result"]["text"]
            start = len(captured)
            with patch.object(exploration, "read_revision", return_value=prior):
                await desk._execute_step(j.job(key), j.claim(key, j.step(key, 2)))
            step = j.step(key, 2)
            self.assertEqual((step["state"], step["error"]), ("done", None))
            data = captured[start]
            self.assertTrue(data["handoff"]["actorRelativePath"].endswith("/"+previous+".md"))
            self.assertEqual(data["currentEvidence"], [])
            self.assertFalse(any(text in str(data) for text in (prior, pick["reason"], pick["reflection"])))
            row = step["result"]
            self.assertTrue(row["text"])
            self.assertFalse(any(x in row["text"] for x in ("瑠璃剛才", "三個情境", "檔案存取受阻")))
            print(K, "write", row["usage"]["input_tokens"], row["usage"]["output_tokens"],
                  len(row["reasoning"]["tools"]), "source_boundary_ok")

    async def test_both_local_authors_can_read_the_exact_reference_via_stdio(self):
        rows = [dict(id=lab.MODEL, provider="ollama", name=lab.local_choices.PREFERRED,
                     levels=[], selectable=True)]
        self.override(patch.object(lab.local_choices, "discover", AsyncMock(return_value=rows)))
        observed = {}

        def respond(data, receipts, system):
            actor = data["author"]
            if "decision" in data:
                return dict(text="正文" + actor, takeaway="創作")
            if data["topics"]:
                path = data["topics"][0]["actorRelativePath"]
                if not receipts:
                    return dict(output=dict(read_personal_file=dict(path=path)))
                observed[actor] = (path, receipts[-1])
            return self.decisions[actor]

        self.enable_personal(respond)
        fixture_factory = author.LLMFactory.create_llm

        def local_factory(**options):
            model = fixture_factory(**options)
            model._uses_responses = False
            return model

        self.override(patch.object(author.LLMFactory, "create_llm", local_factory))
        for actor in (K, Y):
            self.pick(actor, "new", title="自己的備忘")
        keys = {a: await self.enable(a, lab.MODEL) for a in (K, Y)}
        self.now = at(17, "09:00")
        jobs = {a: await self.settle(keys[a]) for a in keys}
        for actor in keys:
            self.pick(actor, "continue", topic=keys[actor])
            self.decisions[actor].update(purpose="read", draft=False)
        self.now = at(17, "14:00")
        for actor in keys:
            job = await self.settle(jobs[actor]["nextJob"], polls=3000)
            path, receipt = observed[actor]
            self.assertEqual(path, f"{keys[actor]}/{keys[actor]}.md")
            self.assertEqual(receipt["sha256"], jobs[actor]["steps"][3]["result"]["digest"])
            self.assertIn("正文" + actor, receipt["result"])
            self.assertNotIn("正文", str(job["experience"]))
            self.assertEqual(job["experience"]["status"], "confirmed")

    async def test_ollama_wire_schema_and_clean_letter(self):
        from open_llm_vtuber.agent.stateless_llm import local_model
        rows = [dict(id=lab.MODEL, provider="ollama", name=lab.local_choices.PREFERRED,
                     levels=["off"], selectable=True)]
        self.override(patch.object(lab.local_choices, "discover", AsyncMock(return_value=rows)))
        self.override(patch.object(local_model, "local_digest", AsyncMock(return_value="fixture")))
        self.enable_personal(lambda *_: None)
        payloads = []
        self.pick(K, "new", title="私有選擇")
        decision = dict(self.decisions[K], draft=False, purpose="social", reflection="私有感想",
                        socialAction="ask/" + Y, next_intent=None)
        calc = dict(output=dict(calculate=dict(expression="22+20")))
        fixtures = [calc, calc, decision,
                    dict(subject="風鈴", text="喜歡什麼音色？")]

        async def reply(*args, **kwargs):
            if args[0].endswith("/show"):
                return httpx.Response(200, json=dict(thinking=dict(values=[False, True])),
                                      request=httpx.Request("POST", args[0]))
            payload = kwargs["json"]
            body = fixtures[len(payloads)]
            payloads.append(payload)
            return httpx.Response(200, json=dict(done=True, done_reason="stop", prompt_eval_count=10,
                eval_count=5, eval_duration=500000000, message=dict(role="assistant", content=json.dumps(body))))

        def factory(**kwargs):
            model = lab.FACTORY(**kwargs)
            model._loopback_client.post = reply
            model.running_model = AsyncMock(return_value={})
            return model

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        await self.enable(Y, lab.MODEL, thinking="off")
        job = await self.settle(await self.enable(K, lab.MODEL, True, thinking="off"))
        self.assertEqual(len(payloads), 4)
        for payload, body in zip(payloads, fixtures):
            jsonschema.validate(body, payload["format"])
            self.assertFalse(payload["truncate"])
        self.assertEqual(payloads[-1]["format"], life_social.SCHEMA)
        self.assertNotRegex(str(payloads[-1]), "私有|privateToolReceipt|22[+]20|roleMemories|actorRelativePath")
        self.assertEqual(job["experience"]["actions"][0]["outcome"], "succeeded")
        self.assertEqual(job["experience"]["actions"][1]["outcome"], "duplicate_stopped")
        self.assertEqual(job["experience"]["evalPerSecond"], 10)
        self.assertEqual(job["experience"]["exchange"]["text"], "喜歡什麼音色？")

    @skipUnless(os.getenv("KURO_LIFE_V3_OLLAMA") == "1", "integration-only Ollama correspondence")
    async def test_real_two_letter_bodies(self):
        """Route a synthetic question and reply. Both clean compositions use real local inference."""
        from open_llm_vtuber.agent.stateless_llm.reasoning import Capability
        model = lab.local_choices.identity(os.getenv("KURO_LIFE_V3_TAG", lab.local_choices.PREFERRED))

        def factory(**kw):
            if kw["system_prompt"] == life_social.LETTER:
                return lab.FACTORY(**kw)

            async def choose(messages, system, reasoning):
                actor = json.loads(messages[0]["content"])["author"]
                yield json.dumps(self.decisions[actor])

            return NS(model=kw["model"], chat_completion=choose, last_usage=self.usage,
                      reasoning_capability=Capability(kw["model"]))

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        y = await self.enable(Y, model, thinking="off")
        self.decisions[K].update(socialAction="ask/" + Y, purpose="social", draft=False)
        first = await self.settle(await self.enable(K, model, True, thinking="off"), polls=18000)
        self.assertIn("exchange", first["experience"])
        self.pick(K, "rest")
        self.decisions[Y].update(socialAction="reply/" + first["id"], purpose="social", draft=False)
        self.now = at(17, "09:00")
        second = await self.settle(y, polls=18000)
        self.assertIn("exchange", second["experience"])
        a, = life_social.exchanges(self.db.db, K)
        self.assertEqual(a, life_social.exchanges(self.db.db, Y)[0])
        self.assertEqual(a["status"], "reply")
        self.assertEqual([m["actor"] for m in a["letters"]], [K, Y])
        self.assertNotEqual(a["letters"][0]["text"], a["letters"][1]["text"])
        print(model, a["status"], len(a["subject"]), [len(m["text"]) for m in a["letters"]])

    @skipUnless(os.getenv("KURO_LIFE_V3_OLLAMA") == "1", "integration-only Ollama grammar")
    async def test_real_v3_grammar(self):
        # Same author, schema, actor root and synthetic paper transport. No production settings or journal.
        self.enable_personal(lambda *_: None)
        model = lab.local_choices.identity(os.getenv("KURO_LIFE_V3_TAG", lab.local_choices.PREFERRED))
        self.override(patch.object(author.LLMFactory, "create_llm", staticmethod(lab.FACTORY)))
        await self.enable(Y, model, thinking="off")
        job = await self.settle(await self.enable(K, model, True, thinking="off"), polls=18000)
        decision = job["steps"][0]["result"]
        self.assertEqual(job["steps"][0]["state"], "done")
        self.assertIn(decision["purpose"], life_actions.PURPOSES)
        self.assertIs(type(decision["draft"]), bool)
        self.assertTrue(job["nextJob"])
        print(model, decision["purpose"], job["outcome"], job["experience"]["status"], decision["usage"])
