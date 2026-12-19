"""Synthetic cross-turn joins. No personal history, external services or model downloads."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from test_turn_recall import MemoryCase
from open_llm_vtuber import character_memory_manager as memory
from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex
from open_llm_vtuber.memory_links import references, matches


class EvidenceLinks(MemoryCase):
    def history(self, key, *rows):
        directory = Path("chat_history") / self.actor
        directory.mkdir(parents=True, exist_ok=True)
        data = [dict(role="human", content=text, turn_id=turn, completion="received",
                     timestamp=date+"T10:00:00+08:00", project_id=project)
                for turn, text, date, project in rows]
        (directory / (key + ".json")).write_text(json.dumps(data), encoding="utf8")

    def test_cross_language_reference_and_matching(self):
        self.assertEqual(references("青空企画の担当は誰？","青空企画のコード名は「北斗星」。"), ("北斗星",))
        self.assertTrue(matches("北斗星は林さんが担当。", ("北斗星",)))
        self.assertFalse(matches("MR-1245", ("MR-124",)))
        self.assertEqual(references("海景公寓多少錢", "海景公寓編號為BK-100。"), ("BK-100",))
        self.assertEqual(references("Where is my ticket?", "user: ticket\nassistant claim: use AC-125"), ())

    def test_project_code_belongs_to_the_same_user_sentence(self):
        query = "海景公寓花了多少錢？"
        self.assertEqual(references(query, "海景公寓還沒下單。山景公寓的訂單為 BK-900。"), ())
        self.assertEqual(references(query, "海景公寓的訂單為 BK-500。山景公寓的訂單為 BK-900。"), ("BK-500",))
        episode = "user: 海景公寓還沒下單\nassistant claim: 代號可能是 BK-100\nuser: 山景公寓為 BK-900"
        self.assertEqual(references(query, episode), ())
        self.assertEqual(references("Which receipt is for Sandbar?", "Sandbar was deferred. Delta is BK-900."), ())
        self.assertEqual(references("美咲負責哪裡？", "林美咲負責「北區」。"), ())

    def test_reference_does_not_cross_a_change_of_subject(self):
        query = "海景公寓花了多少錢？"
        self.assertEqual(references(query, "海景公寓還沒下單，山景公寓的單號是 BK-900。"), ())
        self.assertEqual(references(query, "海景公寓，訂單是 BK-500，山景公寓是 BK-900。"), ("BK-500",))
        self.assertEqual(references(query, "山景公寓是 BK-900，海景公寓的單號是 BK-500。"), ("BK-500",))
        self.assertEqual(references(query, "海景公寓，單號：BK-500。"), ("BK-500",))
        self.assertEqual(references("青空企画の担当は誰？", "青空企画は未定、星空企画の担当は「春音」。"), ())
        self.assertEqual(references("青空企画の担当は誰？", "青空企画、担当は「冬美」。"), ("冬美",))
        ask = "How much did Sandbar cost?"
        self.assertEqual(references(ask, "Sandbar was BK-500. Delta was BK-900."), ("BK-500",))
        self.assertEqual(references(ask, "Sandbar is pending, but Delta is BK-900."), ())
        self.assertEqual(references(ask, "Sandbar costs 3.75, order number: BK-500."), ("BK-500",))

    def test_bad_calendar_dates_cannot_seed_or_follow_a_historical_query(self):
        self.history("valid", ("seed","海景公寓的單號是 BK-500。","2026-01-01",""))
        self.history("invalid", ("bad","BK-500 房租 9000 元。","2026-02-30",""),
                     ("partial","海景公寓目前費用為 9700 元。","2026",""))
        for mode in ("fts", "hybrid"):
            index = ConversationHistoryIndex()
            index.retrieval_mode = mode
            hits = index.search(self.actor, "截至 2026年4月5日海景公寓多少錢？")
            self.assertEqual([r.turn_id for r in hits], ["seed"])

    def test_eligible_answer_preserves_the_speaker_and_respects_the_limit(self):
        from dataclasses import replace
        from open_llm_vtuber.conversation_history_index import ConversationSearchHit
        from open_llm_vtuber.memory_rerank import with_reply
        question = ConversationSearchHit("k", "story", 1, "episode", "2026-01-01", "",
                                        "user: 搬家了。 assistant claim: 搬去哪裡？", 1, "q", (0, 1), "p")
        unrelated = replace(question, history_uid="other", turn_id="o", score=.4)
        reply = replace(question, content="user: 搬到台南。\nassistant claim: 你住在東京！",
                        turn_id="a", message_index=3, source_span=(2, 3))
        ranked = [question, unrelated]
        def joined(candidate, limit=2, root=question):
            return with_reply([root, unrelated], [root, candidate, unrelated], [root, candidate, unrelated], limit)
        selected = joined(reply)
        self.assertEqual(selected[0], question)
        actual = selected[1]
        self.assertEqual((actual.role, actual.message_index, actual.content), ("user", 2, "搬到台南。"))
        self.assertFalse(actual.source_span)
        self.assertNotIn("project_id", actual.to_dict())
        self.assertEqual(joined(reply, 1), ranked)
        self.assertEqual(joined(reply, root=replace(question, content="只是陳述。"))[1], unrelated)
        for wrong in [dict(conf_uid="x"), dict(history_uid="other"), dict(turn_id="q"), dict(project_id=""),
                      dict(message_index=5, source_span=(4,5)), dict(source_span=(2,5)), dict(turn_id=""),
                      dict(content="user: x assistant claim: guessed"), dict(role="ai")]:
            self.assertEqual(joined(replace(reply, **wrong)), ranked)
        # Only eligible candidates enter the window; originals alone grant nothing.
        self.assertEqual(with_reply(ranked, ranked, [reply], 2), ranked)

    def test_adjacent_low_score_only_when_the_answer_is_visible(self):
        directory = Path("chat_history") / self.actor
        directory.mkdir(parents=True, exist_ok=True)
        data = [dict(role=role, content=text, timestamp=date+"T13:30:00+08:00", turn_id=turn, completion=done)
                for turn, date, question, answer in [
                    ("q", "2026-01-01", "講起花園。", "蘭花換盆後搬去哪裡？"),
                    ("a", "2026-01-03", "蘭花搬到新陽台了。", "明白。")]
                for role, text, done in [("human", question, "received"), ("ai", answer, "complete")]]
        (directory / "garden.json").write_text(json.dumps(data), encoding="utf8")
        index = ConversationHistoryIndex()
        def recall(prefix="", **options):
            return [r.turn_id for r in index.search(self.actor, prefix + "蘭花換盆後搬去哪裡？",max_snippets=2,**options)]
        with patch("open_llm_vtuber.conversation_history_index.local_reranker") as model:
            model.return_value.score.side_effect = lambda q, rows: [4 if "換盆" in r else -10 for r in rows]
            self.assertEqual(recall(), ["q","a"])
            self.assertEqual(recall("截至2026年1月2日"), ["q"])
            self.assertEqual(recall(current_turn_id="a"), ["q"])
            with patch.object(memory, "suppressed_sources", return_value={("garden","a")}):
                self.assertEqual(recall(), ["q"])

    def test_cross_day_joins_and_suppression(self):
        self.history("one",("seed","海景公寓的訂單為 BK-100。","2026-01-01",""))
        self.history("two",("answer","BK-100 合計 7800 元。","2026-01-02",""),
                     ("false","BK-1000 合計 999999 元。","2026-01-02",""),
                     ("future","BK-100 合計 8100 元。","2026-03-04",""),
                     ("private","BK-100 合計 2100 元。","2026-01-03","other"))
        index = ConversationHistoryIndex()
        def turns(**kw):
            return [r.turn_id for r in index.search(self.actor,"截至2026年2月1日海景公寓花了多少錢？",
                                                     max_snippets=2, **kw)]
        self.assertEqual(turns(), ["seed","answer"])
        self.assertEqual(turns(current_turn_id="answer"), ["seed"])
        self.assertEqual(turns(exclude_history_uid="two"), ["seed"])
        with patch.object(memory, "suppressed_sources", return_value={("two","answer")}):
            self.assertEqual(turns(), ["seed"])

    def test_same_conversation_separate_turns(self):
        self.history("one",("seed","青空企画の担当は「白鳥葵」。","2026-01-01",""),
                     ("answer","白鳥葵は京都にいます。","2026-01-02",""))
        index = ConversationHistoryIndex()
        with patch("open_llm_vtuber.conversation_history_index.local_reranker") as model:
            model.return_value.score.side_effect = lambda q, texts: [2.0 if "青空" in t else -12.0 for t in texts]
            hits = index.search(self.actor,"青空企画の担当はどこにいる？",max_snippets=2)
        self.assertEqual([h.turn_id for h in hits], ["seed","answer"])

    def test_canonical_entry_scope_and_disabled(self):
        for text, opts in [("天文觀測小組的聯絡人是「美咲」。", {}),
                           ("美咲住在名古屋。", {}),
                           ("美咲住在東京。",dict(status="disabled")),
                           ("美咲住在廣島。",dict(project_id="other",scope_level="project"))]:
            self.assertTrue(memory.add_character_memory(self.actor, text, **opts))
        rows = memory.list_character_memories(self.actor,query_text="天文觀測小組的聯絡人住哪裡？",max_entries=3)
        self.assertEqual([r["content"] for r in rows],["天文觀測小組的聯絡人是「美咲」。","美咲住在名古屋。"])

    def test_distinct_names_and_shared_question_words_are_not_joins(self):
        self.assertFalse(matches("美咲子住在東京。", ("美咲",)))
        self.assertFalse(matches("林美咲住在東京。", ("美咲",)))
        self.assertTrue(matches("美咲住在東京。", ("美咲",)))
        self.assertTrue(matches("由美咲負責。", ("美咲",)))
        self.assertEqual(references("青空企畫誰負責？", "白雲企畫由「小花」負責。"), ())
        self.assertEqual(references("專案進度如何？", "專案進度由「小花」更新。"), ())
        self.assertEqual(references("Who is responsible for project Nimbus?", "Project Rain called BLUE-3."), ())
        self.assertEqual(references("Who is responsible for project Nimbus?", "Project Nimbus called BLUE-3."), ("BLUE-3",))

    def test_ambiguous_names_do_not_select_a_convenient_answer(self):
        self.history("one",("seed","青空企畫的聯絡人是「美咲」。","2026-01-01",""),
                     ("first","美咲住在京都。","2026-01-02",""),
                     ("second","美咲住在東京。","2026-01-03",""))
        hits = ConversationHistoryIndex().search(self.actor,"青空企畫的聯絡人住哪裡？",max_snippets=3)
        self.assertEqual([r.turn_id for r in hits], ["seed"])

    def test_project_and_unassigned_chat_are_not_joined(self):
        for i, (seed, answer) in enumerate([("project",""), ("","project")]):
            self.history("branch"+str(i), ("seed"+str(i),"海景公寓票券為 BK-10"+str(i)+"。","2026-02-01",seed),
                         ("other"+str(i), "BK-10"+str(i)+" 合計 3000 元。","2026-02-02",answer))
            rows = ConversationHistoryIndex().search(self.actor,"海景公寓花了多少錢？",project_id="project",max_snippets=4)
            self.assertTrue(rows)
            self.assertTrue(all("other" not in h.turn_id for h in rows))

    def test_misplaced_legacy_owners_and_future_are_filtered_in_both_read_paths(self):
        def inject(namespace, *entries):
            store = memory._load_store(namespace)
            for key, level, owner, text, start in entries:
                store["entries"].append(dict(id=key, scope_level=level, scope_id=owner, source="manual",
                        content=text, valid_from=start, enabled=True, status="active"))
            memory._save_store(namespace, store)
        inject(self.shared,
               ("wrong","character","another","青空企畫的聯絡人是小語。",""),
               ("leaked","character","another","美咲住在海外。",""),
               ("legacy","global_user","local-user","青空企畫已立案。",""))
        inject(self.actor,
               ("wrong2","character","another","青空企畫已放棄。",""),
               ("future","character",self.actor,"青空企畫已轉售。","2099-01-01T00:00:00+00:00"),
               ("link","character",self.actor,"星河小組的聯絡人是「美咲」。",""))
        def verify():
            rows = memory.list_character_memories(self.actor, query_text="青空企畫之前的進度？", historical=True)
            self.assertEqual([r["id"] for r in rows], ["legacy"])
            rows = memory.list_character_memories(self.actor, query_text="星河小組的聯絡人住哪裡？")
            self.assertNotIn("leaked", [r["id"] for r in rows])
        verify()
        with patch.object(memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError):
            verify()

    def test_competing_evidence_and_only_supported_neighbours(self):
        from unittest.mock import Mock
        from open_llm_vtuber.conversation_history_index import ConversationSearchHit
        from open_llm_vtuber.memory_rerank import ranked_excerpts

        def excerpt(history, i):
            return ConversationSearchHit("a", history, i, "human", "", "", f"row {i}", 0, str(i))
        model = Mock()
        model.score.return_value = [2.0, 1.9, -2.0]
        rows = [excerpt("other", 1), excerpt("same", 2), excerpt("same", 3)]
        ordered = ranked_excerpts(model, "question", rows)
        self.assertEqual(ordered[0].turn_id, "2")
        self.assertTrue(all(item.content in {r.content for r in rows} for item in ordered))
        rows[2] = excerpt("same", 25)
        self.assertEqual(ranked_excerpts(model, "question", rows)[0].turn_id, "1")
        rows.append(excerpt("last", 4))
        model.score.return_value = [2.0, 1.9, 1.8, 2.1]
        self.assertEqual(ranked_excerpts(model, "question", rows)[0].turn_id, "4")
