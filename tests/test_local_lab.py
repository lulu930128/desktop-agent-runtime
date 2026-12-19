"""Isolated local life dispatch. Real Ollama smoke is opt-in, never uses real journals."""
import asyncio
import json
import os
import httpx
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

import test_autonomous_life as fixture
from open_llm_vtuber.agent_workspace import author, exploration, life_budget, local_choices, personal_turn, turn_models
from open_llm_vtuber.agent.stateless_llm import model_usage_meter

K, Y = fixture.K, fixture.Y
MODEL = local_choices.identity(local_choices.PREFERRED)
FACTORY = author.LLMFactory.create_llm


class LocalLab(IsolatedAsyncioTestCase):
    def observe_pets(self):
        from open_llm_vtuber.desktop_sessions import DesktopSessions
        events = {K: [], Y: [], "qt": []}
        self.desktop.recipients = lambda actor: DesktopSessions.recipients(self.desktop, actor)
        self.desktop.pet_actors = {K: K, Y: Y}
        for uid in events:
            async def send(text, target=uid):
                events[target].append(json.loads(text))
            self.host.client_roles[uid] = "qt-primary" if uid == "qt" else "pet-presentation"
            self.host.client_connections[uid] = NS(send_text=send)
        return events

    async def pet_events(self, events):
        await asyncio.gather(*(task for task, _ in self.desk.pet_activity.pending.values()))
        self.assertFalse(events["qt"])
        for actor in (K, Y):
            for event in events[actor]:
                self.assertEqual(event, dict(type="pet-activity", actor=actor, activity=event["activity"]))
        return {actor: [x["activity"] for x in events[actor]] for actor in (K, Y)}

    async def test_slow_or_rebound_presentation_cannot_block_or_replay_activity(self):
        events = self.observe_pets()
        feed = self.desk.pet_activity
        started, release = asyncio.Event(), asyncio.Event()
        old = []

        async def slow(text):
            old.append(json.loads(text)["activity"])
            started.set()
            await release.wait()

        self.host.client_connections[K] = NS(send_text=slow)
        feed.active(K, "reading")
        await asyncio.wait_for(started.wait(), timeout=1)
        feed.emit(K, "writing")
        feed.emit(Y, "not-a-cue")
        feed.emit(Y, "rest")
        self.desktop.pet_actors[K] = Y
        release.set()
        self.assertEqual(await self.pet_events(events), {K: [], Y: ["rest"]})
        self.assertEqual(old, ["reading"])
        feed.end(K)
        self.assertFalse(feed.timers)
        self.assertFalse(feed.pending)

    for method in ("override", "persona", "model", "paper", "start", "stop", "settle", "pick",
                   "create", "enable_personal", "cmd", "enable", "wait_for"):
        locals()[method] = getattr(fixture.LifeTests, method)

    async def asyncSetUp(self):
        await fixture.LifeTests.asyncSetUp(self)
        self.override(patch.object(life_budget, "catalog", fixture.RAW_CATALOG))
        self.override(patch.object(turn_models, "launcher", return_value=(None, [], ())))
        self.override(patch.object(turn_models, "account_models", AsyncMock(side_effect=AssertionError("cloud"))))
        self.override(patch.object(exploration, "role_memories", side_effect=AssertionError("chat memory")))
        self.override(patch.object(model_usage_meter, "spool", lambda event: None))

    async def test_provider_only_retries_explicit_input_rejection(self):
        error = "request (10503 tokens) exceeds the available context size (8192 tokens), try increasing it"
        for status, data, code in [
            (400, dict(error=error), "local_input_too_long"),
            (500, dict(error=error), "local_response"),
            (400, dict(error=error, eval_count=1), "local_response"),
            (400, dict(error=error + " PRIVATE"), "local_response"),
            (200, dict(done_reason="length", prompt_eval_count=500, eval_count=20), "local_context"),
        ]:
            llm = NS(temperature=None, model="fixture", response_schema={}, client=NS(timeout=10),
                     _local_catalog="http://127.0.0.1:11434/api/tags",
                     _metrics=local_choices.OllamaLLM._metrics,
                     _loopback_client=NS(post=AsyncMock(return_value=httpx.Response(status, json=data))))
            row = dict(mapped=False)
            failure = await local_choices.OllamaLLM._ollama_work(llm, [], "", row)
            self.assertEqual(failure.code, code)
            self.assertNotIn("PRIVATE", str(row) + str(failure))
            if code == "local_context":
                self.assertEqual(row["output_tokens"], 20)

    def test_evidence_budget_preserves_late_labels_and_originals(self):
        data = dict(papers=[dict(label=f"S1.{i}", title="海流", abstract="海洋溫度" * 1000)
                            for i in range(1, 11)])
        original = author.pack(data)
        reduced = author.lab_evidence(data, "s" * 3000, [], 16384)
        rows = json.loads(reduced)["papers"]
        self.assertLessEqual(len(reduced.encode()) + 3000, (16384 - 2048) * 3)
        self.assertEqual(rows[-1]["label"], "S1.10")
        self.assertTrue(all(r["excerpt"] and len(r["abstract"]) > 1 for r in rows))
        later = author.lab_evidence(data, "s" * 3000, [{"content":"x"*4000}], 16384)
        self.assertLess(len(later), len(reduced))
        self.assertEqual(author.pack(data), original)
        self.assertEqual(author.lab_evidence(data, "", [], 65536), original)

    async def run_overflow(self, *, choose=False, recover=False, code="local_input_too_long"):
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        self.pick(K, "new", title="海流", query="ocean circulation")
        attempts = []
        original = author.paper_rows

        def long_papers(*args):
            return [dict(p, abstract="Ocean circulation. " * 100) for p in original(*args)]

        def factory(**kw):
            self.assertEqual(kw["work_num_ctx"], 16384)
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                if "decision" not in data and not choose:
                    yield json.dumps(self.decisions[K])
                    return
                attempts.append(data["papers"])
                if recover and len(attempts) == 2:
                    llm.last_usage = self.usage.copy()
                    yield json.dumps(dict(findings=[dict(source="S1.1", point="研究")], takeaway="摘要"))
                else:
                    llm.last_usage = None
                    yield author.ProviderFailure("rejected", code)
            llm = NS(model=kw["model"], chat_completion=respond, last_usage=self.usage.copy())
            return llm

        self.override(patch.object(author, "paper_rows", long_papers))
        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        key = await self.enable(K, MODEL, True)
        job = await self.settle(key, "completed" if code == "local_input_too_long" else "blocked")
        return job, attempts, await self.cmd("life")

    async def run_length_stop(self, *, counts=True, choose=False):
        from open_llm_vtuber.agent.stateless_llm import local_model
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        self.override(patch.object(local_model, "local_digest", AsyncMock(return_value="test")))
        self.pick(K, "new", title="海流")
        requests = []

        async def reply(*args, **kwargs):
            messages = kwargs["json"]["messages"]
            data = json.loads(next(row["content"] for row in messages if row["role"] == "user"))
            if not choose and "decision" not in data:
                return httpx.Response(200, json=dict(done=True, done_reason="stop",
                    message=dict(role="assistant", content=json.dumps(self.decisions[K])),
                    prompt_eval_count=10, eval_count=5))
            requests.append(1)
            result = dict(done=True, done_reason="length", prompt_eval_count=510,
                          message=dict(role="assistant", content="PRIVATE unfinished"))
            if counts:
                result["eval_count"] = 40
            return httpx.Response(200, json=result)

        def factory(**kw):
            llm = FACTORY(**kw)
            llm._loopback_client.post = reply
            return llm

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        key = await self.enable(K, MODEL, True)
        job = await self.settle(key, "completed" if counts else "blocked")
        step = job["steps"][0 if choose else 2]
        self.assertEqual(step["error"], "model_local_context")
        self.assertNotIn("PRIVATE", str(job))
        self.assertEqual(len(requests), 1)
        self.assertFalse(list(self.space.rglob("*.md")))
        return job, await self.cmd("life")

    async def test_200_length_with_usage_keeps_charge_and_advances_once(self):
        job, snap = await self.run_length_stop()
        self.assertEqual(snap["usage"]["tokens"], 565)
        self.assertEqual(job["outcome"], "context_exceeded")
        self.assertEqual(self.db.job(job["nextJob"])["state"], "queued")
        self.assertEqual(job["steps"][3]["state"], "skipped")
        self.assertEqual(snap["usage"]["unknown"], 0)

    async def test_200_length_on_choosing_has_no_history(self):
        job, snap = await self.run_length_stop(choose=True)
        self.assertEqual(snap["usage"]["tokens"], 550)
        self.assertEqual(job["outcome"], "context_exceeded")
        self.assertEqual(exploration.read_history(self.db.path, K)["recent"], [])
        self.assertEqual(self.db.job(job["nextJob"])["state"], "queued")

    async def test_200_length_without_both_counters_stays_unconfirmed(self):
        job, snap = await self.run_length_stop(counts=False)
        self.assertEqual(snap["usage"]["unknown"], 1)
        self.assertIsNone(job["nextJob"])
        await self.stop()
        await self.start()
        self.assertEqual(self.db.job(job["id"])["state"], "blocked")
        self.assertIsNone(self.db.job(job["id"])["nextJob"])

    async def test_bad_keywords_never_leave_the_lab_or_discard_a_decision(self):
        from open_llm_vtuber.agent_workspace import web_observation
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        self.pick(K, "new", title="海流", query="ocean: temperature")
        key = await self.enable(K, MODEL, True)
        job = await self.settle(key)
        self.assertFalse(self.public)
        self.assertEqual(job["steps"][0]["result"]["querySkipped"], "invalid_public_keywords")
        self.assertEqual(job["steps"][1]["state"], "skipped")
        self.assertNotIn("ocean:", str(job))
        self.assertEqual(job["outcome"], "saved")
        self.assertEqual(self.db.job(job["nextJob"])["state"], "queued")
        view = await web_observation.read(self.db, K, "library", dict(kind="research"))
        self.assertEqual(view["rows"][0]["querySkipped"], "invalid_public_keywords")
        for query in ("海洋溫度", "ocean  temperature", "Sample Name", "project 1234567"):
            pick = exploration.lab_decision(dict(self.decisions[K], publicQuery=query), key, [],
                                            ["角色記憶「Sample Name」"], False)
            self.assertEqual(pick["querySkipped"], "invalid_public_keywords")
            self.assertNotIn(query, str(pick))
        private = exploration.lab_decision(dict(self.decisions[K], publicQuery="ocean data"), key, [], [], True)
        self.assertEqual(private["querySkipped"], "private_context")
        self.assertNotIn("ocean data", str(private))

    async def test_invalid_lab_decision_never_invents_a_topic_or_blocks_the_next_period(self):
        events = self.observe_pets()
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        self.pick(K, "new", title="  ", query="ocean temperature")
        key = await self.enable(K, MODEL, True)
        job = await self.settle(key)
        self.assertEqual(job["outcome"], "decision_rejected")
        self.assertEqual(await self.pet_events(events), {K: ["thinking", "failure"], Y: []})
        self.assertEqual(job["steps"][0]["error"], "invalid_activity_topic")
        self.assertEqual([s["state"] for s in job["steps"][1:]], ["skipped"] * 3)
        self.assertFalse(self.public)
        self.assertEqual(exploration.read_history(self.db.path, K)["recent"], [])
        self.assertEqual(self.db.job(job["nextJob"])["state"], "queued")

    async def test_retry_only_rejected_write(self):
        job, attempts, snap = await self.run_overflow(recover=True)
        self.assertEqual(job["outcome"], "saved")
        self.assertEqual(len(attempts), 2)
        self.assertTrue(attempts[1][0]["excerpt"])
        self.assertEqual(self.db.db.execute(
            "SELECT count(*) FROM events WHERE job=? AND step=1 AND kind='started'", (job["id"],)
        ).fetchone()[0], 1)
        self.assertEqual(snap["usage"]["tokens"], 10)
        self.assertEqual(snap["usage"]["unknown"], 0)
        self.assertEqual(sum(bool(r.get("rejected")) for r in snap["usage"]["recent"]), 1)
        self.assertEqual(job["steps"][2]["result"]["citations"], ["S1.1"])

    async def test_exhausted_context_keeps_next_period(self):
        job, attempts, snap = await self.run_overflow()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(job["outcome"], "context_exceeded")
        self.assertEqual(job["steps"][2]["error"], "model_local_input_too_long")
        self.assertEqual(job["steps"][3]["state"], "skipped")
        self.assertFalse(list(self.space.rglob("*.md")))
        self.assertEqual(self.db.job(job["nextJob"])["state"], "queued")
        self.assertEqual(snap["usage"]["unknown"], 0)
        self.assertEqual(exploration.read_history(self.db.path, K)["recent"][0]["outcome"], "context_exceeded")

    async def test_oversize_choice_does_not_invent_history(self):
        job, attempts, snap = await self.run_overflow(choose=True)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(job["outcome"], "context_exceeded")
        self.assertEqual(exploration.read_history(self.db.path, K)["recent"], [])
        self.assertEqual(self.db.job(job["nextJob"])["state"], "queued")

    async def test_ambiguous_failure_does_not_retry(self):
        job, attempts, snap = await self.run_overflow(code="local_response")
        self.assertEqual(len(attempts), 1)
        self.assertFalse(job["nextJob"])
        self.assertEqual(snap["usage"]["unknown"], 1)

    async def test_public_peer_question_optional_and_survives_restart(self):
        events = self.observe_pets()
        from open_llm_vtuber.agent_workspace import peer_review
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        self.pick(K, "new", title="不公開的標題", query="ocean circulation")
        contexts = []
        def factory(**kw):
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                contexts.append(data)
                actor = data["author"]
                if "decision" in data:
                    yield json.dumps(dict(findings=[dict(source="S1.1", point="不公開的評估")],
                                          invite=f"{Y}/S1.1/limits", takeaway="不公開的結論"))
                elif actor == Y:
                    letter = data["peerQuestions"][0]
                    self.assertEqual(letter["sender"], K)
                    self.assertNotIn("不公開", str(data))
                    yield json.dumps(dict(self.decisions[Y], reply=letter["request"] + "/check_sample"))
                else:
                    yield json.dumps(self.decisions[actor])
            return NS(model=kw["model"], chat_completion=respond, last_usage=self.usage.copy())
        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        other = await self.enable(Y, MODEL)
        key = await self.enable(K, MODEL, True)
        first = await self.settle(key)
        self.assertEqual(first["outcome"], "saved")
        lookups = list(self.public)
        self.assertEqual(peer_review.letters(self.db, Y)[0]["request"], key)
        cues = await self.pet_events(events)
        self.assertEqual([c for c in cues[K] if c != "idle"], ["thinking", "reading", "writing", "writing", "saved"])
        self.assertEqual(cues[Y], ["peer"])
        self.assertEqual(self.db.job(other)["due"], fixture.at(17, "09:00"))
        await self.stop()
        await self.start()
        self.pick(K, "rest")
        self.now = fixture.at(17, "09:00")
        self.assertEqual((await self.settle(other))["outcome"], "rest")
        self.assertEqual((await self.settle(first["nextJob"]))["outcome"], "rest")
        cues = await self.pet_events(events)
        self.assertIn("peer", cues[K])
        self.assertIn("rest", cues[Y])
        view = peer_review.context(self.db, K, "choose", {})
        self.assertEqual(view["peerFeedback"][0]["answer"], "check_sample")
        topic = self.db.step(key, 0)["result"]["topicId"]
        follow = peer_review.context(self.db, K, "write", {}, topic=topic)["peerFeedback"]
        self.assertEqual(follow[0]["answer"], "check_sample")
        self.assertNotIn("excerpt", follow[0])
        for actor, focus in [(K, "other"), (K, None), (Y, topic)]:
            self.assertNotIn("peerFeedback", peer_review.context(self.db, actor, "write", {}, topic=focus))
        self.assertNotIn("peerQuestions", peer_review.context(self.db, Y, "choose", {}))
        self.assertEqual(self.public, lookups)
        invalid = {"citations": ["S1.1"]}
        peer_review.attach(invalid, {"invite": f"{Y}/S1.2/limits"}, {"peerReaders": {Y:"Yuki"}},
                           [{"label":"S1.2"}])
        self.assertNotIn("offer", invalid)

    async def draft_scenario(self, correct=False, state="completed"):
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        self.pick(K, "new", title="海流", query="ocean circulation")
        drafts = []

        def factory(**kw):
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                if "decision" not in data:
                    self.assertTrue(all(not {"address","digest","references"}.intersection(t) for t in data["topics"]))
                    yield json.dumps(self.decisions[K])
                elif data["papers"]:
                    yield json.dumps(dict(findings=[dict(source="S1.1", point="文獻摘要")], takeaway="摘要"))
                else:
                    self.assertIn("[P.S1.1]", data["previousRevision"])
                    self.assertEqual(data["handoff"]["references"][0]["label"], "P.S1.1")
                    drafts.append(len(messages))
                    tag = "P.S1.1" if correct and len(drafts) == 2 else "S1.1"
                    yield json.dumps(dict(text=f"延續 [{tag}]", takeaway="繼續"))
            return NS(model=kw["model"], chat_completion=respond, last_usage=self.usage.copy())

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        key = await self.enable(K, MODEL, True)
        first = await self.settle(key)
        self.pick(K, "continue", topic=key)
        self.now = fixture.at(17, "09:00")
        job = await self.settle(first["nextJob"], state)
        self.assertEqual(drafts, [1, 2])
        self.assertEqual((await self.cmd("life"))["usage"]["tokens"], 25)
        return job

    async def test_prior_draft_source_is_attributed_after_one_correction(self):
        job = await self.draft_scenario(correct=True)
        self.assertEqual(job["outcome"], "saved")
        writing = job["steps"][2]["result"]
        self.assertEqual(writing["citations"], [])
        self.assertEqual(writing["priorCitations"], ["P.S1.1"])
        self.assertEqual(writing["corrected"], "paper_citations_invalid")
        path = self.space / job["steps"][3]["result"]["address"]
        self.assertIn("前稿 [P.S1.1]", path.read_text(encoding="utf8"))

    async def test_observer_history_is_scoped_and_read_only(self):
        from open_llm_vtuber.agent_workspace import web_work
        from open_llm_vtuber.agent_workspace.records import WorkError
        job = await self.draft_scenario(correct=True)
        gateway = NS(desktop=NS(workspace=NS(journal=self.db, configurations=lambda: {K: {}, Y: {}},
                                              failure=False, stopping=False)))

        async def read(action, actor=K, **payload):
            return await web_work.handle(gateway, actor, action, payload, None, False)

        count = self.db.db.total_changes
        library = await read("library", kind="research", q="海流")
        self.assertEqual([r["outcome"] for r in library["rows"]], ["saved", "saved"])
        current, prior = library["rows"]
        self.assertEqual(current["topic"], prior["topic"])
        older = await read("library", kind="activity", topic=current["topic"], before=current["cursor"])
        self.assertEqual(older["rows"], [prior])
        thread = await read("library", kind="research", topic=current["topic"], before=current["cursor"])
        self.assertEqual(thread["rows"], [prior])
        self.assertEqual(thread["progress"], dict(total=2, saved=2, rejected=0, blocked=0, first=prior["at"]))
        self.assertNotIn("progress", await read("library", Y, kind="research", topic=current["topic"]))
        self.assertEqual((await read("library", Y, kind="research"))["rows"], [])
        self.assertEqual((await read("library", kind="shared"))["rows"], [])
        revision = await read("revision", job=job["id"])
        self.assertEqual(revision["sources"][0]["label"], "P.S1.1")
        self.assertTrue(revision["sources"][0]["inherited"])
        self.assertEqual(revision["notes"][0]["prior"], prior["job"])
        self.assertEqual(revision["notes"][0]["citations"], ["P.S1.1"])
        self.assertIn("延續", revision["notes"][0]["text"])
        with self.assertRaises(WorkError):
            await read("revision", Y, job=job["id"])
        for payload in (dict(kind="experiments", actor2=Y), dict(kind="activity", before=True),
                        dict(kind="all"), dict(kind="research", topic="invalid")):
            with self.assertRaises(WorkError):
                await read("library", **payload)
        with self.assertRaises(WorkError):
            await web_work.handle(gateway, K, "library", {"kind":"activity"}, "ignored", True)
        self.assertEqual(self.db.db.total_changes, count)
        revision_path = "/".join(job["steps"][3]["result"]["address"].split("/")[1:])
        file = await read("workspace", kind="read", path=revision_path)
        self.assertIn("延續", file["text"])
        self.assertIn("problem", await read("workspace", Y, kind="read", path=revision_path))
        self.assertEqual(self.db.db.total_changes, count)

    async def test_observer_run_receipts_and_files(self):
        from open_llm_vtuber.agent_workspace.web_observation import read
        from kuro_launcher.agent_work_contract import SPACE_ACTORS
        root = self.space / SPACE_ACTORS[K]
        for file, data in {"main.py": "print('hello')", "token.txt": "password=PRIVATE",
                           "big": "z"*270000, "invalid.bin": "\x00", "do-not-show": "sensitive"}.items():
            (root / file).write_text(data, encoding="utf8")
        self.assertTrue((await read(self.db, K, "workspace", dict(kind="list", path="")))["entries"])
        self.assertIn("print", (await read(self.db, K, "workspace", dict(kind="read", path="main.py")))["text"])
        for path in ("big", "invalid.bin", "token.txt", "../do-not-show", ".actor-id", "C:/a", "a:b"):
            doc = await read(self.db, K, "workspace", dict(kind="read", path=path))
            self.assertIn("problem", doc, path)
            self.assertNotIn("text", doc)
        job = await self.draft_scenario()
        trial = dict(actor=K, job=job["id"], seq=2, project="demo")
        self.db.reserve_personal("personal:pending", experiment=trial)
        self.db.reserve_personal("personal:failed", experiment=trial)
        self.db.finish_personal("personal:failed", dict(ok=False, exit=3, reason="command_failed",
                                                      result="password=PRIVATE"))
        self.db.reserve_personal("personal:unmapped")
        self.db.reserve_personal("personal:wrong", experiment=dict(trial, actor=Y))
        count = self.db.db.total_changes
        runs = (await read(self.db, K, "library", dict(kind="experiments")))["rows"]
        self.assertEqual([r["reason"] for r in runs], ["command_failed", "personal_result_unknown"])
        self.assertNotIn("PRIVATE", str(runs))
        self.assertFalse((await read(self.db, Y, "library", dict(kind="experiments")))["rows"])
        self.assertEqual((await read(self.db, K, "revision", dict(job=job["id"])))["errors"][0]["reason"],
                         "paper_citations_invalid")
        self.assertEqual(self.db.db.total_changes, count)

    async def test_rejected_draft_keeps_previous_and_advances_once(self):
        events = self.observe_pets()
        job = await self.draft_scenario()
        cues = await self.pet_events(events)
        self.assertEqual(cues[K].count("saved"), 1)
        self.assertEqual(cues[K][-1], "failure")
        self.assertEqual(cues[Y], [])
        self.assertEqual(job["outcome"], "draft_rejected")
        self.assertEqual(job["steps"][2]["error"], "paper_citations_invalid")
        self.assertEqual(job["steps"][3]["state"], "skipped")
        self.assertEqual(len(list(self.space.rglob("*.md"))), 1)
        await self.stop()
        await self.start()
        self.assertEqual(fixture.life.current(self.db, K)["id"], job["nextJob"])
        self.assertEqual(self.db.job(job["nextJob"])["due"], fixture.at(17, "14:00"))

    async def test_repair_old_rejected_draft_ignores_unknown_and_runs_once(self):
        with patch.object(fixture.life, "close_rejected_period", return_value=False):
            await self.draft_scenario(state="blocked")
        key = fixture.life.current(self.db, K)["id"]
        self.assertEqual(self.db.job(key)["state"], "blocked")
        s = fixture.life.state(self.db, K)
        with self.db.write():
            fixture.life.put(self.db, K, dict(s, unknown="pending"))
        await self.stop()
        await self.start()
        self.assertEqual(self.db.job(key)["state"], "blocked")
        with self.db.write():
            fixture.life.put(self.db, K, s)
        await self.stop()
        await self.start()
        self.assertEqual(self.db.detail(key)["outcome"], "draft_rejected")
        self.assertEqual(fixture.life.current(self.db, K)["id"], self.db.job(key)["nextJob"])

    async def test_acknowledge_or_resume_advances_only_known_rejected_draft(self):
        with patch.object(fixture.life, "close_rejected_period", return_value=False):
            failed = await self.draft_scenario(state="blocked")
        key = failed["id"]
        state = fixture.life.state(self.db, K)
        request = "b" * 32
        with self.db.write():
            fixture.life.put(self.db, K, dict(state, unknown=request))
        attempt = self.db.step(key, 2)["attempt"]
        for retry in ({}, {"retryUnknown": True}):
            with self.assertRaisesRegex(author.WorkError, "finish_receipt_first"):
                await self.desk.execute_authorized("fixture", dict(action="resume", job=key,
                                                   operation=fixture.uuid4().hex, **retry))
        self.assertEqual(self.db.step(key, 2)["error"], "paper_citations_invalid")
        self.assertEqual(self.db.step(key, 2)["attempt"], attempt)
        self.assertTrue(self.db.detail(key)["usagePending"])
        reply = await self.cmd("lifeControl", control="acknowledge", expected=state["version"], request=request)
        self.assertEqual(self.db.db.execute(
            "SELECT count(*) FROM events WHERE job=? AND step=2 AND kind='started'", (key,)).fetchone()[0], 1)
        self.assertNotEqual(reply["job"], key)
        self.assertEqual(reply["job"], self.db.job(key)["nextJob"])
        self.assertEqual(self.db.job(key)["outcome"], "draft_rejected")
        self.assertFalse(self.db.detail(key)["usagePending"])
        self.assertFalse(fixture.life.state(self.db, K).get("unknown"))
        self.assertEqual(len(list(self.space.rglob("*.md"))), 1)

    async def test_paused_failed_write_can_retire_after_owner_resume(self):
        with patch.object(fixture.life, "close_rejected_period", return_value=False):
            failed = await self.draft_scenario(state="blocked")
        info = fixture.life.state(self.db, K)
        await self.cmd("lifeControl", control="pause", expected=info["version"])
        await self.stop()
        await self.start()
        self.assertEqual(self.db.job(failed["id"])["state"], "blocked")
        result = await self.cmd("lifeControl", control="resume", expected=info["version"]+1)
        self.assertEqual(self.db.job(failed["id"])["nextJob"], result["job"])
        self.assertEqual(self.db.job(result["job"])["state"], "queued")

    async def test_disabled_finishing_clears_failed_draft_without_new_work(self):
        with patch.object(fixture.life, "close_rejected_period", return_value=False):
            failed = await self.draft_scenario(state="blocked")
        state = fixture.life.state(self.db, K)
        with self.db.write():
            fixture.life.put(self.db, K, dict(state, enabled=False, reason="finishing"))
        await self.stop()
        await self.start()
        self.assertEqual(self.db.job(failed["id"])["outcome"], "draft_rejected")
        self.assertIsNone(self.db.job(failed["id"])["nextJob"])
        self.assertIsNone(fixture.life.state(self.db, K)["job"])

    def test_fresh_peer_invites_do_not_wait_behind_unanswered_mail(self):
        from open_llm_vtuber.agent_workspace.peer_review import window
        items = list(range(12))
        groups = [window(items, i) for i in range(6)]
        self.assertTrue(all(len(group)==3 and group[0]==0 for group in groups))
        self.assertEqual({n for group in groups for n in group}, set(items))

    def test_oversize_topics_preserve_options_and_evidence_in_owner_store(self):
        data = dict(topics=[dict(topicId=str(i),title="探索",takeaway="海洋"*128,excerpt="資料"*512,
                                 reason="理由"*210) for i in range(16)],
                    papers=[],previousRevision="摘要"*3500)
        before = author.pack(data)
        payload = author.lab_evidence(data, "", [], 8192, compact=True)
        short = json.loads(payload)
        self.assertEqual([row["topicId"] for row in short["topics"]], [str(i) for i in range(16)])
        self.assertLess(len(payload.encode()), (8192-2048)*3)
        self.assertEqual(author.pack(data),before)

    def test_decision_constraints(self):
        variants = exploration.local_decisions([])
        self.assertEqual([s["properties"]["choice"]["enum"] for s in variants], [["new"], ["rest"]])
        for row in variants:
            self.assertEqual(row["properties"]["topicId"]["enum"], [""])
        prior = [dict(choice="new", topicId="a"*32), dict(choice="abandon", topicId="b"*32)]
        for row in exploration.local_decisions(prior):
            fields = row["properties"]
            if fields["choice"]["enum"][0] in exploration.WORK:
                self.assertEqual(fields["publicQuery"]["pattern"], "^(" + author.KEYWORDS + ")?$")
            if fields["choice"]["enum"][0] not in ("new", "rest"):
                self.assertEqual(fields["topicId"]["enum"], ["a"*32])

    async def test_two_independent_local_actors(self):
        active = []
        seen = []
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED,
                     levels=["off"], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))

        def factory(**kw):
            self.assertTrue(kw["local_only"])
            self.assertEqual(kw["llm_provider"], "ollama_llm")
            self.assertEqual(kw["base_url"], "http://127.0.0.1:11434/v1")
            async def respond(messages, system):
                data = json.loads(messages[0]["content"])
                actor = data["author"]
                self.assertEqual(data["roleMemories"], [])
                self.assertFalse(data["observations"])
                self.assertFalse(active)
                active.append(actor)
                await asyncio.sleep(.05)
                seen.append(active.pop())
                yield json.dumps(self.decisions[actor])
            return NS(model=kw["model"], chat_completion=respond, last_usage=self.usage)

        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        jobs = [await self.enable(actor, MODEL, True) for actor in (K,Y)]
        for key in jobs:
            await self.settle(key)
        self.assertCountEqual(seen, [K,Y])
        for actor in (K,Y):
            self.assertEqual((await self.cmd("life", actor))["usage"]["tokens"], 5)
        rows.clear()
        self.now = fixture.at(17, "09:00")
        self.desk.touch()
        await self.wait_for((await self.cmd("life"))["job"], "model_unavailable")
        for _ in range(400):
            if not self.desk.active and fixture.life.state(self.db, Y)["reason"] == "model_unavailable":
                break
            await asyncio.sleep(.01)
        self.assertEqual(fixture.life.state(self.db, Y)["reason"], "model_unavailable")
        self.assertEqual(len(seen), 2)

    @skipUnless(os.getenv("KURO_LAB_RUN_TEST") == "1", "local Docker image required")
    async def test_autonomous_project_dispatch(self):
        events = self.observe_pets()
        from kuro_launcher.agent_work_contract import SPACE_ACTORS
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        registry_type = personal_turn.ServerRegistry

        def respond(data, receipts, system):
            self.assertIn("run_project", system)
            if "decision" not in data:
                return {"output": self.decisions[data["author"]]}
            calls = [
                {"create_personal_folder": {"path": "Projects"}},
                {"create_personal_folder": {"path": "Projects/demo"}},
                {"save_personal_file": {"path": "Projects/demo/main.py", "text": "print(7*6)"}},
                {"run_project": {"project": "demo", "command": "python main.py > out/value"}},
            ]
            if len(receipts) < len(calls):
                return {"output": calls[len(receipts)]}
            self.assertTrue(all(r["ok"] for r in receipts), receipts)
            return {"output": dict(text="demo", takeaway="done", speech="")}

        self.enable_personal(respond)
        self.override(patch.object(personal_turn, "ServerRegistry", registry_type))
        for actor in (K, Y):
            self.pick(actor, "new", title="demo")
            await self.settle(await self.enable(actor, MODEL, True), polls=2500)
            files = list((self.space / SPACE_ACTORS[actor]).glob("Projects/demo/Runs/*/value"))
            self.assertEqual([file.read_bytes().strip() for file in files], [b"42"])
            cues = await self.pet_events(events)
            self.assertIn("experiment", cues[actor])
            self.assertIn("experiment-success", cues[actor])

    async def test_lab_files_and_calendar_isolated(self):
        from kuro_launcher.agent_work_contract import SPACE_ACTORS
        rows = [dict(id=MODEL, provider="ollama", name=local_choices.PREFERRED, levels=[], selectable=True)]
        self.override(patch.object(local_choices, "discover", AsyncMock(return_value=rows)))
        other = self.space / SPACE_ACTORS[Y] / "note.txt"
        other.write_text("other-actor", encoding="utf8")
        outside = self.root / "unrelated"
        outside.mkdir()
        (outside / "note.txt").write_text("project-data", encoding="utf8")

        def respond(data, receipts, system):
            calls = [
                {"calculate": {"expression": "6*7"}},
                {"save_personal_file": {"path":"note.txt", "text":"mine"}},
                {"read_personal_file": {"path":"note.txt"}},
                {"read_personal_file": {"path":"../" + SPACE_ACTORS[Y] + "/note.txt"}},
                {"save_personal_file": {"path":str(outside / "new.txt"), "text":"bad"}},
                {"move_personal_file": {"path":"note.txt", "destination":"../../unrelated/new.txt"}},
                {"list_my_plans": {}},
            ]
            self.assertNotIn("other-actor", str(receipts))
            self.assertNotIn("project-data", str(receipts))
            if len(receipts) < len(calls):
                return {"output":calls[len(receipts)]}
            self.assertEqual([r["ok"] for r in receipts], [True,True,True,False,False,False,True])
            self.assertEqual(receipts[0]["result"], "42")
            self.assertEqual(receipts[2]["result"], "mine")
            return {"output":self.decisions[K]}

        registry_type = personal_turn.ServerRegistry
        self.enable_personal(respond)
        self.override(patch.object(personal_turn, "ServerRegistry", registry_type))
        await self.settle(await self.enable(K, MODEL, True), polls=2500)
        self.assertEqual(other.read_text(encoding="utf8"), "other-actor")
        self.assertEqual((self.space / SPACE_ACTORS[K] / "note.txt").read_text(encoding="utf8"), "mine")
        self.assertFalse((outside / "new.txt").exists())

    async def test_lab_private_reads_and_workspace(self):
        from kuro_launcher.agent_work_contract import SPACE_ACTORS
        from open_llm_vtuber.agent_workspace import lab_workspace
        profile = self.configs[K]
        basic = profile.character_config.agent_config.agent_settings.basic_memory_agent
        basic.use_mcpp = True
        basic.mcp_enabled_servers = ["kuro-web", "project-workspace", *lab_workspace.PRIVATE]
        step = dict(actor=K, job="test", seq=0, attempt="t")
        journal = NS(receipt=lambda key: dict(found=False), step=lambda *args: dict(state="running", attempt="t"),
                     reserve_personal=lambda key:None)
        turn = personal_turn.PersonalTurn.for_step(journal, step, profile, "", None, lab=True)
        self.assertNotIn("project-workspace",turn.registry.servers)
        for identity in ("kuro-mail::mail.list_unread", "kuro-schedule::schedule_list",
                         "memory-core::search", "personal-asset-os::get_asset_overview",
                         "kuro-filesystem::search_past_conversations"):
            self.assertIn(identity,turn.private)
        for identity in ("kuro-mail::mail.refresh", "kuro-schedule::google_write", "project-workspace::read_file",
                         "memory-core::memory_propose_change_set", "kuro-mail::mail.auth_start"):
            self.assertFalse((await turn.call("private_read",dict(tool=identity,arguments="{}")))["ok"])
        try:
            self.assertTrue((await turn.call("save_personal_file",dict(path="work.txt",text="abc")))["ok"])
            r = await turn.call("read_personal_file",dict(path="work.txt"))
            self.assertEqual(r["result"], "abc")
            params = dict(path="work.txt",text="123",expected_sha256=r["sha256"])
            self.assertTrue((await turn.call("append_text_file",params))["ok"])
            self.assertFalse((await turn.call("append_text_file",params))["ok"])
            r = await turn.call("read_personal_file",dict(path="work.txt"))
            self.assertTrue((await turn.call("patch_text_file",dict(path="work.txt",old="abc",new="xyz",
                                                                    expected_sha256=r["sha256"])))["ok"])
            self.assertIn("xyz123",(await turn.call("search_text",dict(path="work.txt",query="xyz")))["result"])
            root = self.space / SPACE_ACTORS[K]
            self.assertEqual((root / "work.txt").read_text(), "xyz123")
            os.link(root / "work.txt", self.root / "hardlink")
            self.assertFalse((await turn.call("read_personal_file",dict(path="work.txt")))["ok"])
            import _winapi
            _winapi.CreateJunction(str(self.space / SPACE_ACTORS[Y]),str(root/"link"))
            self.assertFalse((await turn.call("save_personal_file",dict(path="link/test",text="bad")))["ok"])
        finally:
            await turn.stack.aclose()
        definition = NS(name="search", inputSchema={}, annotations=NS(readOnlyHint=True, destructiveHint=False))
        turn.client = NS(discover_tools=AsyncMock(return_value=NS(complete=True,tools=[definition])),
                         call_tool=AsyncMock(return_value=NS(status="succeeded",result_received=True,
                                                           is_error=False,model_text=lambda:"private fixture")))
        request = dict(tool="memory-core::search",arguments='{"query":"fixture"}')
        self.assertTrue((await turn.call("private_read",request))["ok"])
        self.assertFalse((await turn.call("search_web",dict(query="private fixture")))["ok"])
        definition.annotations.readOnlyHint=False
        self.assertFalse((await turn.call("private_read",request))["ok"])
        turn.client.call_tool.assert_awaited_once()

    async def test_closed_dispatch(self):
        profile = self.configs[K]
        basic = profile.character_config.agent_config.agent_settings.basic_memory_agent
        basic.use_mcpp = True
        basic.mcp_enabled_servers = ["kuro-web", "project-workspace", "kuro-filesystem", "omi-search"]
        step = dict(actor=K, job="test", seq=0, attempt="t")
        journal = NS(receipt=lambda key: dict(found=True), step=lambda *args: dict(state="running", attempt="t"))
        turn = personal_turn.PersonalTurn.for_step(journal, step, profile, "", None, lab=True)
        self.assertEqual(set(turn.registry.servers), {"kuro-web", "kuro-filesystem", "personal-workspace"})
        self.assertTrue(set(personal_turn.PUBLIC).issubset(turn.names))
        self.assertEqual(turn.registry.servers["kuro-filesystem"].allowed_tools, ["search_past_conversations"])
        self.assertNotIn("read_file", turn.registry.servers["kuro-filesystem"].allowed_tools)
        self.assertIn("fetch_content", turn.names)
        self.assertIn("save_personal_file", turn.names)
        self.assertNotIn("search_past_conversations", turn.names)
        for name,args in [("read_file", {"path":"C:/project/other"}), ("search_past_conversations", {}),
                          ("fetch_content", {"url":"https://localhost"}), ("search_web", {"query":"C:/project"}),
                          ("search_web", {"query":"ocean", "action":"replay"})]:
            self.assertFalse((await turn.call(name,args))["ok"])
        self.assertEqual((await turn.call("calculate", {"expression":"8 * (1800 + 700)"}))["result"], "20000")
        for expression in ("1/0", "9**99999", "open(1)", "().__class__"):
            self.assertFalse((await turn.call("calculate", {"expression":expression}))["ok"])
        for tool in ("advanced_search_web", "smart_search_web"):
            self.assertFalse((await turn.call(tool, {"question":"C:/project/secret"}))["ok"])
        self.assertIsNone(turn.client)
        self.assertEqual(turn.registry.servers["kuro-web"].env["KURO_WEB_BRAVE_ENABLED"], "0")
        self.assertNotIn("KURO_WEB_BRAVE_API_KEY", turn.registry.servers["kuro-web"].env)
        response = NS(status="succeeded",result_received=True,is_error=False,
                      model_text=lambda:"URL: https://example.org/science")
        turn.client = NS(call_tool=AsyncMock(return_value=response))
        self.assertTrue((await turn.call("search_web", {"query":"ocean waves"}))["ok"])
        self.assertTrue((await turn.call("fetch_content", {"url":"https://example.org/science"}))["ok"])
        self.assertFalse((await turn.call("fetch_content", {"url":"https://example.org/other"}))["ok"])

    @skipUnless(os.getenv("KURO_LAB_WEB") == "1", "optional public web and real stdio")
    async def test_public(self):
        profile = self.configs[K]
        basic = profile.character_config.agent_config.agent_settings.basic_memory_agent
        basic.use_mcpp = True
        basic.mcp_enabled_servers = ["kuro-web", "kuro-filesystem"]
        step = dict(actor=K, job="test", seq=0, attempt="t")
        journal = NS(receipt=lambda key: dict(found=True), step=lambda *args: dict(state="running", attempt="t"))
        turn = personal_turn.PersonalTurn.for_step(journal, step, profile, "", None, lab=True)
        try:
            reply = await turn.call("search_web", {"query":"ocean waves physics"})
            print("search", reply["ok"], reply.get("reason"), len(getattr(turn,"public_links", ())), flush=True)
            self.assertTrue(reply["ok"])
            self.assertTrue(turn.public_links)
            for link in sorted(turn.public_links)[:3]:
                fetched = await turn.call("fetch_content", {"url":link})
                print("read", fetched["ok"], fetched.get("reason"), flush=True)
                if fetched["ok"]:
                    return
            self.fail("public page unavailable")
        finally:
            await turn.stack.aclose()

    @skipUnless(os.getenv("KURO_LAB_CONTEXT_SMOKE") == "1", "optional real Ollama research write")
    async def test_real_long_write(self):
        # Keep the decision deterministic. Only the write uses the installed model.
        from open_llm_vtuber.agent.stateless_llm.reasoning import Capability
        self.pick(K, "new", title="海流與溫度", query="ocean circulation")
        async def choose(messages, system, reasoning):
            yield json.dumps(self.decisions[K])

        def factory(**kw):
            if not self.calls:
                self.calls.append("choice")
                return NS(model=kw["model"], chat_completion=choose, last_usage=self.usage,
                          reasoning_capability=Capability(kw["model"]))
            self.assertEqual(kw["work_num_ctx"], 16384)
            return FACTORY(**kw)

        def papers(request):
            abstract = ("Sea temperature at 10 m: 20.84 C, at 50 m: 17.63 C. "
                        "Ocean circulation transports heat. Seasonal changes vary with depth. ") * 29
            items = [dict(DOI=f"10.1234/sample{i}", title=[f"Ocean circulation {i}"],
                          published={"date-parts":[[2020]]}, abstract=abstract) for i in range(10)]
            return httpx.Response(200, json={"message":{"items":items}})

        await self.desk.papers.client.aclose()
        self.desk.papers.client = httpx.AsyncClient(transport=httpx.MockTransport(papers))
        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        # Leave the other local researcher enabled but not due so that this
        # exercises the optional invitation schema without dispatching them.
        scheduled = await self.enable(Y, MODEL, thinking="off")
        job = await self.settle(await self.enable(K, MODEL, True, thinking="off"), polls=14000)
        self.assertEqual(self.db.job(scheduled)["state"], "queued")
        self.assertEqual(job["outcome"], "saved")
        self.assertEqual(len(job["steps"][1]["result"]["items"]), 10)
        result = job["steps"][2]["result"]
        self.assertTrue(result["citations"])
        if "offer" in result:
            self.assertIn(result["offer"]["source"], result["citations"])
            self.assertEqual(result["offer"]["to"], Y)
        print("real local write", result["usage"], len(result["citations"]), "invited", "offer" in result, flush=True)
        self.assertGreater(result["usage"]["input_tokens"], 8192)

    @skipUnless(os.getenv("KURO_LAB_CONTEXT_SMOKE") == "1", "optional real Ollama review")
    async def test_real_optional_peer_decision(self):
        from open_llm_vtuber.agent_workspace import peer_review
        self.override(patch.object(author.LLMFactory, "create_llm", staticmethod(FACTORY)))
        invitation = dict(request="a"*32, sender=K, to=Y, at=self.now, question="limits", ref="doi:10.1234/sample",
                          title="Seasonal ocean temperatures", level="abstract", answer=None, replied=None,
                          excerpt="A pilot survey of two shallow stations measured temperature on one afternoon.")
        read = peer_review.context
        def fixture_letters(journal, actor, phase, names, *, topic=None):
            data = read(journal, actor, phase, names, topic=topic)
            if phase == "choose":
                data["peerQuestions"] = [invitation]
            return data

        self.override(patch.object(peer_review, "context", fixture_letters))
        key = await self.enable(Y, MODEL, True, thinking="off")
        job = await self.settle(key, polls=14000)
        decision = job["steps"][0]["result"]
        self.assertEqual(job["steps"][0]["state"], "done")
        self.assertIsNotNone(decision.get("choice"))
        if "reply" in decision:
            self.assertEqual(decision["reply"]["request"], invitation["request"])
            self.assertIn(decision["reply"]["answer"], peer_review.ANSWERS)
        print("real optional peer decision", decision["choice"], decision.get("reply",{}).get("answer"), flush=True)

    @skipUnless(os.getenv("KURO_LAB_SMOKE") == "1", "optional real local Ollama")
    async def test_real(self):
        self.override(patch.object(author.LLMFactory, "create_llm", staticmethod(FACTORY)))
        for actor in (K,Y):
            basic = self.configs[actor].character_config.agent_config.agent_settings.basic_memory_agent
            basic.use_mcpp = True
            basic.mcp_enabled_servers = ["kuro-filesystem"]
            if os.getenv("KURO_LAB_WEB") == "1":
                basic.mcp_enabled_servers.append("kuro-web")
            key = await self.enable(actor, MODEL, True, thinking="off")
            job = await self.settle(key, polls=14000)
            snap = await self.cmd("life", actor)
            print(actor, job["steps"][0]["result"].get("choice"), snap["usage"]["tokens"], flush=True)
            self.assertGreater(snap["usage"]["tokens"], 0)
