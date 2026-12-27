"""Cross-namespace writes and retrieval under real synthetic repository roots."""
import asyncio
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from open_llm_vtuber import character_memory_manager as manager
from open_llm_vtuber.character_memory_repository import memory_namespaces


class MemoryCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        self.root = Path(temp.name)
        os.chdir(self.root)
        env = patch.dict(
            os.environ, KURO_MEMORY_ROOT=str(self.root / "memories"),
            KURO_MEMORY_ENCODER_DIR="", KURO_MEMORY_RERANKER_DIR="",
        )
        env.start()
        self.addCleanup(env.stop)
        self.actor, self.shared = memory_namespaces("synthetic")
        self.repo = manager._MEMORY_REPOSITORY


class Formation(MemoryCase):
    def form(self):
        return manager.process_character_memory_turn(
            conf_uid=self.actor, history_uid="test", turn_id="my-turn",
            user_text="請記住桌上的書是日文原著，書架有兩本字典，叫我明子。",
            observed_at="2026-12-12T23:51:00+08:00",
        )

    def test_one_publication_per_namespace_and_none_for_replay(self):
        with patch.object(self.repo, "save", wraps=self.repo.save) as published:
            self.assertTrue(self.form()[0])
            self.assertEqual([call.args[0] for call in published.call_args_list], [self.actor, self.shared])
            self.assertEqual(len(self.repo.load(self.actor)["entries"]), 2)
            self.assertEqual(len(self.repo.load(self.shared)["entries"]), 1)
            self.assertFalse(self.form()[0])
            self.assertEqual(published.call_count, 2)

    def test_concurrent_edit_after_first_publication_survives_and_turn_resumes(self):
        publish = self.repo.save

        def concurrent(namespace, snapshot):
            publish(namespace, snapshot)
            if namespace == self.actor:
                shared = self.repo.load(self.shared)
                shared["suppressed_spans"] = [["another", "history", "suppressed"]]
                publish(self.shared, shared)

        with patch.object(self.repo, "save", concurrent):
            with self.assertRaisesRegex(ValueError, "changed since read"):
                self.form()
        previous = self.repo.store_path(self.actor).read_bytes()
        self.assertTrue(self.form()[0])
        self.assertEqual(previous, self.repo.store_path(self.actor).read_bytes())
        self.assertEqual(len(self.repo.load(self.actor)["entries"]), 2)
        shared = self.repo.load(self.shared)
        self.assertEqual(shared["suppressed_spans"], [["another", "history", "suppressed"]])
        self.assertEqual(len(shared["entries"]), 1)
        self.assertEqual(shared["entries"][0]["evidence"]["turn_id"], "my-turn")

class ScopedHistory(MemoryCase):
    def store(self, actor, name, rows, title=""):
        from open_llm_vtuber import chat_history_manager as history

        target = Path(history._get_safe_history_path(actor, name))
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(json.dumps([{"role": "metadata", "title": title}, *rows]), encoding="utf-8")

    def test_neither_interior_ref_nor_mixed_project_can_ground_a_continuation(self):
        from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex

        self.store(self.actor, "mixed", [
            dict(role="human", content="原問題", turn_id="a", completion="received"),
            dict(role="ai", content="centralZ99", turn_id="a", completion="complete",
                 experience_refs=["private"]),
            dict(role="human", content="那後來呢", turn_id="b", completion="received"),
            dict(role="ai", content="沒有進展", turn_id="b", completion="complete"),
            dict(role="human", content="公共問題", turn_id="c", completion="received"),
            dict(role="ai", content="projectG88", project_id="other", turn_id="c", completion="complete"),
        ])
        index = ConversationHistoryIndex()
        self.assertEqual(index.search(self.actor, "centralZ99"), [])
        self.assertEqual(index.search(self.actor, "projectG88"), [])
        self.assertTrue(index.search(self.actor, "projectG88", project_id="other"))
        self.assertTrue(index.search(self.actor, "進展"))

    def test_append_and_cold_projection_agree_on_central_exclusion_and_title(self):
        from open_llm_vtuber import chat_history_manager as history
        from open_llm_vtuber.conversation_history_index import _CONVERSATION_HISTORY_INDEX as index

        name = "mixed"
        self.store(self.actor, name, [
            dict(role="human", content="privateC47", central_grant="test", turn_id="p", completion="received"),
            dict(role="ai", content="ok", central_grant="test", turn_id="p", completion="complete"),
        ], title="privateC47")
        index.sync(self.actor)
        for i, (user, reply) in enumerate([("原問題", "centralZ99"), ("那後來呢", "publicA81")]):
            turn = str(i)
            history.store_message(self.actor, name, "human", user, turn_id=turn, completion="received")
            history.store_message(self.actor, name, "ai", reply, turn_id=turn, completion="complete",
                                  experience_refs=("private",) if not i else None)
        for cold in (False, True):
            if cold:
                index.sync(self.actor)
            self.assertEqual(index.search(self.actor, "centralZ99"), [])
            hits = index.search(self.actor, "publicA81")
            self.assertTrue(hits)
            for hit in hits:
                self.assertNotIn("centralZ99", hit.content)
                self.assertNotIn("privateC47", hit.title)

    def test_history_mcp_binds_each_role_and_project_per_session(self):
        for actor in ("first", "second"):
            self.store(actor, "past", [
                dict(role="human", content=f"Skylark {actor}Home", project_id="home"),
                dict(role="human", content=f"Skylark {actor}Office", project_id="office"),
            ])
            self.store(actor, "current", [dict(role="human", content=f"Skylark {actor}Now")])
        asyncio.run(self.exercise_stdio())

    async def exercise_stdio(self):
        from open_llm_vtuber.mcpp.mcp_client import MCPClient
        from open_llm_vtuber.mcpp.tool_manager import ToolManager
        from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
        from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
        from open_llm_vtuber.mcpp.server_registry import ServerRegistry

        owner = "kuro-filesystem"
        read = owner + "::search_past_conversations"
        entry = Path(__file__).resolve().parents[1] / "local_mcp/filesystem_tools_server.py"
        config = self.root / "source.json"
        config.write_text(json.dumps({"mcp_servers": {owner: dict(
            command=sys.executable, args=[str(entry)], allowed_tools=["search_past_conversations"],
        )}}), encoding="utf-8")
        registry = ServerRegistry(config)
        adapter = ToolAdapter(registry)
        _, openai, claude = await adapter.get_tools([owner])
        tools = ToolManager(openai, claude, adapter.get_last_formatted_tools_dict())
        tools.bind_discovery(adapter, [owner])
        self.assertEqual(set(tools.tools), {read})

        async def query(actor, peer, project):
            client = MCPClient(registry)
            executor = ToolExecutor(client, tools, actor=actor)
            async with executor.turn_session(project_id=project, history_uid="current"):
                args = {"query": "Skylark", "conf_uid": peer}
                self.assertEqual(executor.check_call(read, args).reason_code, "history_actor_mismatch")
                rejected = await client.call_tool(owner, "search_past_conversations", args)
                self.assertFalse(rejected.may_have_executed)
                self.assertEqual(rejected.reason_code, "history_actor_mismatch")
                failed, text, _, _ = await executor.run_single_tool(read, "test", {"query": "Skylark"})
                self.assertFalse(failed)
                self.assertIn(actor + project.title(), text)
                self.assertNotIn(actor + "Now", text)
                self.assertNotIn(actor + ("Office" if project == "home" else "Home"), text)
                self.assertNotIn(peer, text)
            self.assertIsNone(client.history_scope)

        await asyncio.gather(query("first", "second", "home"), query("second", "first", "office"))

class LocalProfiles(MemoryCase):
    def test_profile_presence_respects_explicit_lexical_and_incomplete_install(self):
        from kuro_launcher.memory_profiles import configure_memory_profiles, ENCODER, RERANKER, PROFILES, FILES

        env = {}
        configure_memory_profiles(env, self.root)
        self.assertFalse(env)
        for folder in PROFILES.values():
            profile = self.root / "models" / "retrieval" / folder
            profile.mkdir(parents=True)
            (profile / FILES[0]).touch()
            configure_memory_profiles(env, self.root)
            self.assertNotIn(RERANKER, env)
            (profile / FILES[1]).touch()
        env = {ENCODER: ""}
        configure_memory_profiles(env, self.root)
        self.assertEqual(env, {ENCODER: ""})
        env = {RERANKER: ""}
        configure_memory_profiles(env, self.root)
        self.assertTrue(env[ENCODER])
        self.assertFalse(env[RERANKER])

    def test_unknown_or_tampered_profile_is_not_loaded_and_search_remains_lexical(self):
        from kuro_launcher.memory_profiles import configure_memory_profiles, PROFILES, FILES
        from open_llm_vtuber.memory_profile import retrieval_status
        from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex

        for name, folder in PROFILES.items():
            os.environ.pop(name, None)
            profile = self.root / "models" / "retrieval" / folder
            profile.mkdir(parents=True)
            for file in FILES:
                (profile / file).write_bytes(b"broken")
        configure_memory_profiles(os.environ, self.root)
        folder = self.root / "chat_history" / self.actor
        folder.mkdir(parents=True)
        (folder / "past.json").write_text(json.dumps([dict(role="human", content="marigold")]), encoding="utf8")
        self.assertEqual(ConversationHistoryIndex().search(self.actor, "marigold")[0].content, "marigold")
        self.assertTrue(all(s["state"] == "failed" for s in retrieval_status().values()))
        for key in PROFILES:
            os.environ[key] = ""
        self.assertTrue(all(s["state"] == "off" for s in retrieval_status().values()))

    def test_two_concurrent_first_readers_share_loader_and_status_is_passive(self):
        from concurrent.futures import ThreadPoolExecutor
        from types import SimpleNamespace
        import threading
        from open_llm_vtuber.memory_profile import LocalProfile

        entered = threading.Event()
        resume = threading.Event()
        calls = []

        def load(model, tokenizer):
            calls.append(model.stat().st_size)
            entered.set()
            assert resume.wait(5)
            return SimpleNamespace(revision="test-profile")

        profile = LocalProfile("SYNTHETIC", load)
        os.environ[profile.env] = str(self.root)
        model = self.root / "model_quint8_avx2.onnx"
        (self.root / "tokenizer.json").touch()
        self.assertIsNone(profile())
        self.assertEqual(profile.status()["state"], "unavailable")
        model.touch()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(profile), pool.submit(profile)
            self.assertTrue(entered.wait(5))
            self.assertEqual(profile.status()["state"], "loading")
            resume.set()
            self.assertIs(a.result(5), b.result(5))
        self.assertEqual(profile.status(), {"state": "loaded", "revision": "test-profile"})
        self.assertEqual(calls, [0])
        model.write_bytes(b"new")
        self.assertIsNot(a.result(), profile())
        self.assertEqual(calls, [0, 3])

class EvidenceWindows(MemoryCase):
    def test_indexed_pair_keeps_middle_sentences_decimal_points_and_turns(self):
        from open_llm_vtuber.memory_episode import episode_messages
        rows = [
            dict(role="human", content="先說明目的。手稿在小川處。明天再去。", turn_id="A"),
            dict(role="ai", content="單價 1.25 歐元。參考 example.net/a.b 。", turn_id="A", completion="complete"),
        ]
        [(position, pair)] = episode_messages(rows)
        self.assertEqual(position, 1)
        self.assertEqual(pair["source_span"], [0, 1])
        self.assertEqual(pair["content"], "user: " + rows[0]["content"] + "\nassistant claim: " + rows[1]["content"])

    def test_packed_window_preserves_each_speaker_and_the_scored_passage(self):
        from open_llm_vtuber.memory_episode import episode_messages
        from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex, ConversationSearchHit
        from open_llm_vtuber.memory_rerank import ranked_excerpts
        from unittest.mock import Mock

        query = "azalea"
        rows = [
            dict(role="human", content="開頭\n" + "甲"*500 + "azalea 在山區。" + "乙"*500, turn_id="A"),
            dict(role="ai", content="還沒決定。", turn_id="A", completion="complete"),
            dict(role="human", content="那後來呢？", turn_id="B"),
            dict(role="ai", content="後記。"*200 + "azalea 改在海邊。", turn_id="B", completion="complete"),
        ]
        pair = list(episode_messages(rows))[-1][1]
        self.assertEqual(pair["source_turns"], ["A", "B"])
        hit = ConversationSearchHit(self.actor, "test", 3, "episode", "", "", pair["content"], 0.4,
                                    turn_id="B", source_span=(0, 3))
        index = ConversationHistoryIndex()

        def pack(group):
            return index._pack_hits(group, max_snippets=4, token_budget=520, query_text=query)

        ranker = Mock()
        ranker.score.return_value = [2.]
        final, = pack(ranked_excerpts(ranker, query, pack([hit])))
        self.assertLessEqual(len(final.content), 360)
        self.assertIn("azalea 在山區", final.content)
        self.assertIn("assistant claim: 還沒決定。 user: 那後來呢？ assistant claim:", final.content)
        self.assertIn("azalea 改在海邊", final.content)
        ranker.score.assert_called_once_with(query, [final.content])
        self.assertEqual(final.source_span, (0, 3))

    def test_question_before_midnight_does_not_disclose_later_reply(self):
        from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex

        rows = [
            dict(role="human", content="收到山茶花文件了嗎？", timestamp="2026-04-11T23:59:14", turn_id="A"),
            dict(role="ai", content="山茶花回執 Apricot599", timestamp="2026-04-12T00:00:59", turn_id="A",
                 completion="complete"),
            dict(role="human", content="後來呢？", timestamp="2026-04-12T07:00:00", turn_id="B"),
            dict(role="ai", content="山茶花補件 pendingG9", turn_id="B", completion="complete"),
        ]
        ScopedHistory.store(self, self.actor, "overnight", rows)
        index = ConversationHistoryIndex()

        def lookup(day):
            return " ".join(h.content for h in index.search(self.actor, "山茶花 as of " + day))

        before = lookup("2026-04-11")
        after = lookup("2026-04-12")
        self.assertIn("山茶花", before)
        self.assertNotIn("Apricot599", before)
        self.assertIn("Apricot599", after)
        self.assertNotIn("pendingG9", after)
        self.assertTrue(index.search(self.actor, "pendingG9"))
        for day in ("截至 2026年4月11日", "2026年4月11日時点", "2026/4/11 為止",
                    "as of 2026-4-11", "截止到２０２６年４月１１日"):
            with self.subTest(day=day):
                result = " ".join(h.content for h in index.search(self.actor, day + " 山茶花"))
                self.assertIn("山茶花", result)
                self.assertNotIn("Apricot599", result)
        long_question = "山茶花 " + "詳細說明" * 250 + " 以2026年4月11日為止"
        result = " ".join(h.content for h in index.search(self.actor, long_question))
        self.assertIn("山茶花", result)
        self.assertNotIn("Apricot599", result)
        from open_llm_vtuber.character_memory_manager import infer_memory_read_plan
        self.assertEqual(infer_memory_read_plan(long_question).cutoff, "2026-04-11")
        self.assertFalse(index.search(self.actor, "截至2026-02-30，山茶花"))
        self.assertTrue(index.search(self.actor, "2026年4月11日之後，山茶花 Apricot599"))


class TurnReaders(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from threading import Event
        from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
        from open_llm_vtuber import personal_experience

        self.agent = BasicMemoryAgent.__new__(BasicMemoryAgent)
        self.experience = personal_experience
        self.entered, self.release, self.finished = Event(), Event(), Event()
        self.addCleanup(self.release.set)
        self.open_turn("A", "first", "one")

    def open_turn(self, turn, project, history):
        self.agent.apply_history_memory("fixture", history, [
            {"_source_turn": turn, "_source_project": project, "role": "user", "content": turn}
        ])
        self.agent._memory_turn_id = turn
        self.agent._memory_project_id = project

    def delayed(self, actor, project, query, *, references, used):
        if project == "first":
            try:
                self.entered.set()
                assert self.release.wait(5)
                used.append("first-ref")
                return "first-result"
            finally:
                self.finished.set()
        used.append("second-ref")
        return "second-result"

    async def test_as_of_limits_the_open_conversation_without_rewriting_or_advancing_it(self):
        agent = self.agent
        agent._short_term_memory_token_budget = 4200
        agent._short_term_memory_min_recent_messages = 8
        messages = [
            dict(role="human", content="先前問題", timestamp="2026-04-11T23:59:00+08:00", turn_id="A"),
            dict(role="ai", content="隔日回覆", timestamp="2026-04-12T00:01:00+08:00", turn_id="A"),
            dict(role="human", content="無日期", turn_id="B"),
        ]
        events = [dict(type="tool_call", timestamp="2026-04-12T00:00:01", detail=dict(stage="execution"))]
        agent.apply_history_memory("fixture", "one", agent.prepare_history_memory(messages, events))
        agent._add_message("current", "assistant")
        before = await agent._working_for_turn()
        self.assertEqual(len(before), 5)
        cursor = agent._exercise_cursor
        for question in ("截至 2026年4月11日還記得嗎？", "2026/4/11時点", "as of 2026-04-11"):
            selected = await agent._working_for_turn(question)
            self.assertEqual([item["content"] for item in selected], ["先前問題"])
        self.assertIs(agent._exercise_cursor, cursor)
        self.assertFalse(await agent._working_for_turn("截至2026-02-30"))
        self.assertEqual(await agent._working_for_turn("What happened on 2026-04-11?"), before)
        self.assertEqual(await agent._working_for_turn(), before)

    async def test_cancelled_thread_cannot_attach_references_to_another_project(self):
        a = self.agent
        with patch.object(self.experience, "context", self.delayed):
            old = asyncio.create_task(a._recall_for_turn("上一句"))
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
            old.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await old
            self.open_turn("B", "second", "two")
            self.assertEqual(await a._recall_for_turn("上一句"), "second-result")
            self.release.set()
            self.assertTrue(await asyncio.to_thread(self.finished.wait, 5))
        self.assertIsNone(a.experience_references("A"))
        self.assertEqual(a.experience_references("B"), ("second-ref",))
        self.assertEqual(a._memory[-1]["_experience_refs"], ("second-ref",))

    async def test_reloaded_same_history_does_not_revive_detached_prompt(self):
        a = self.agent
        with patch.object(self.experience, "context", self.delayed):
            old = asyncio.create_task(a._recall_for_turn("上一句"))
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
            self.open_turn("A", "first", "one")
            self.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await old
        self.assertNotIn("_experience_refs", a._memory[-1])
        self.assertIsNone(a.experience_references("A"))

    async def test_immediate_recall_captures_opaque_references_even_if_empty(self):
        a = self.agent
        previous = ["ref-1"]
        a._memory.insert(0, dict(_source_project="first", _source_turn="earlier", _experience_refs=previous))
        with patch.object(self.experience, "context", return_value="已撤回") as context:
            self.assertEqual(await a._recall_for_turn("上一句"), "已撤回")
            self.assertEqual(context.call_args.kwargs["references"], ("ref-1",))
            self.assertEqual(a.experience_references("A"), ())
            a._memory_turn_id = "B"
            a._memory.append(dict(_source_turn="B", _source_project="first"))
            await a._recall_for_turn("上一句")
            self.assertEqual(context.call_args.kwargs["references"], ())

    async def test_delayed_short_term_read_cannot_restore_old_exercise(self):
        a = self.agent
        a._short_term_memory_token_budget = a._short_term_memory_min_recent_messages = 0
        a._memory[0]["_central"] = True
        a._memory.insert(0, dict(role="assistant", content="【日文語練習｜jp-abc】"))

        def check(*args):
            self.entered.set()
            assert self.release.wait(5)
            return True

        with patch.object(self.experience, "permits_dialogue", check):
            old = asyncio.create_task(a._working_for_turn())
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 5))
            self.open_turn("B", "second", "two")
            self.release.set()
            with self.assertRaises(asyncio.CancelledError):
                await old
        self.assertEqual(a._exercise_cursor, (None, 0, None))
        self.assertEqual(a._memory[-1]["content"], "B")
