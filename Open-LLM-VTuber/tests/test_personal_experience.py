import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from open_llm_vtuber import chat_history_manager as history, personal_experience as experience
from open_llm_vtuber.character_memory_manager import finish_pending_turns


class PersonalExperienceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        self.config = Path("host.json").resolve()
        self.grant = str(uuid4())
        self.project = "selected"
        self.actor = "kuro_01"
        self.rule = dict(character_id=self.actor, project_id=self.project, grant_id=self.grant)
        self.config.write_text(json.dumps(dict(api_url="http://127.0.0.1:1/api/v1",
                                              read=[], capture=[self.rule])), encoding="utf-8")
        env = patch.dict(os.environ, {experience.SETTING:str(self.config), "KURO_MEMORY_ROOT":tmp.name})
        env.start()
        self.addCleanup(env.stop)
        self.thread = history.create_new_history(self.actor)

    def save(self, text, *, project="selected", live=True):
        turn = uuid4().hex
        history.store_message(self.actor,self.thread,"human",text,turn_id=turn,completion="received",
                              project_id=project,capture_live_source=live)
        return turn

    def test_role_preference_pins_only_declared_names_before_worker_restart(self):
        original = {"mira": "old", "yuki": "peer", "other": "elsewhere"}
        with patch.object(experience, "_role_aliases", original):
            self.save("Mira可以叫我青禾，Yuki用正常名字就好。")
            path, = experience.pending_dir(self.actor).glob("*.json")
            job = json.loads(path.read_bytes())
            self.assertNotIn("青禾", path.read_text(encoding="utf-8"))
            self.assertNotIn("elsewhere", path.read_text(encoding="utf-8"))
            source = experience.source_data(job)
            with patch.object(experience, "_role_aliases", {"mira": "new", "yuki": "new_peer"}):
                items = experience.findings(source["text"], job)
                self.assertEqual([r["applies_to_roles"] for r in items], [["old"], ["peer"]])

    def test_unregistered_nickname_before_restart_stays_unregistered(self):
        with patch.object(experience, "_role_aliases", {}):
            self.save("Mira可以叫我青禾。")
        path, = experience.pending_dir(self.actor).glob("*.json")
        job = json.loads(path.read_bytes())
        with patch.object(experience, "_role_aliases", {"mira": "new"}):
            self.assertEqual(experience.findings(experience.source_data(job)["text"], job), [])

    def test_empty_roster_does_not_keep_a_prior_hosts_aliases(self):
        from types import SimpleNamespace as NS
        from open_llm_vtuber.desktop_sessions import DesktopSessions

        primary = NS(conf_uid="a", character_name="A")
        desktop = DesktopSessions.__new__(DesktopSessions)
        desktop.profiles, desktop.failures = None, {}
        config = NS(desktop_aliases={}, model_fields_set={"desktop_aliases"})
        desktop.host = NS(default_context_cache=NS(character_config=primary, config=config))
        with patch.object(experience, "_role_aliases", {"yuki": "former"}), patch.object(experience, "_role_labels", {}):
            desktop.peers()
            self.assertEqual(experience._role_aliases, {})
            self.assertEqual(experience._role_labels, {"a":"A"})

    def test_opt_out_never_reaches_capture_or_search_even_before_reply(self):
        from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex
        index = ConversationHistoryIndex()
        index.sync(self.actor)
        for suffix, code in (("也不要記憶這次測試。", "nacre4318"), ("請不要記憶。", "hazel8770")):
            with self.subTest(suffix=suffix):
                prompt = "我今天完成了 " + code + " 的畫，不要另找資料，" + suffix
                turn = self.save(prompt)
                self.assertIsNone(history.get_history(self.actor, self.thread, strict=True)[-1].get("central_grant"))
                self.assertNotIn(turn, (json.loads(p.read_bytes())["turn"]
                                        for p in experience.pending_dir(self.actor).glob("*.json")))
                self.assertFalse(index.search(self.actor, code, project_id=self.project))
                # A different request can arrive while the first one has no reply yet.
                self.save("我另有一個問題。", live=False)
                history.store_message(self.actor, self.thread, "ai", "已經看到 " + code, turn_id=turn,
                                      project_id=self.project, completion="complete")
                self.assertFalse(index.search(self.actor, code, project_id=self.project))
                index.sync(self.actor)
                self.assertFalse(index.search(self.actor, code, project_id=self.project))
                self.assertIn(prompt, [m["content"] for m in history.get_history(self.actor, self.thread, strict=True)])

    def test_only_live_selected_source_binds_ownership_before_reply(self):
        self.save("Synthetic replay",live=False)
        self.save("Wrong scope",project="other")
        self.save("password=fixture")
        self.save("今天我完成了筆記，這個不要記。")
        turn = self.save("昨天我跟朋友吃飯。")
        path = next(experience.pending_dir(self.actor).glob("*.json"))
        self.assertEqual(json.loads(path.read_bytes())["turn"],turn)
        self.assertEqual(len(list(path.parent.glob("*.json"))),1)
        self.assertNotIn("吃飯",path.read_text(encoding="utf-8"))
        self.assertEqual(experience.source_data(json.loads(path.read_bytes()))["central_grant"],self.grant)
        history.store_message(self.actor,self.thread,"ai","Synthetic reply",turn_id=turn,
                              project_id=self.project,completion="complete",formation_rule="")
        self.assertFalse(list(path.parent.parent.glob("*.json")))
        # Disable configuration to exercise the compatible rollback/read boundary.
        with patch.dict(os.environ,{experience.SETTING:""}):
            with patch("open_llm_vtuber.character_memory_manager.process_character_memory_turn") as legacy:
                finish_pending_turns(self.actor,self.thread,turn,{})
                legacy.assert_not_called()
            self.assertTrue(path.is_file())
            self.assertTrue(experience.centrally_managed_turn(self.actor,turn))
        self.assertEqual(len(history.get_history(self.actor,self.thread,strict=True)),6)

    def test_untrusted_inputs_do_not_become_personal_facts(self):
        job = dict(history=self.thread,turn=uuid4().hex,observed="2026-12-11T10:20:00+08:00")
        for text in ["如果我完成了比賽", "角色設定：我搬家了。","小說裡我完成了任務",
                     "他說「我已經完成」。","公司機密：我完成了報表。"]:
            with self.subTest(text=text):
                self.assertEqual(experience.findings(text,job),[])
        clauses = experience.findings("Kuro可以叫我青禾，Yuki用正常名字就好。",job)
        self.assertEqual([item["applies_to_roles"] for item in clauses],[["kuro_01"],["yumi_01"]])
        self.assertNotIn("青禾",clauses[1]["title"])

    def test_invalid_settings_preserve_original_history(self):
        self.config.write_text("{",encoding="utf-8")
        self.save("This turn remains in History")
        self.assertEqual(history.get_history(self.actor,self.thread,strict=True)[0]["content"],
                         "This turn remains in History")
        self.assertFalse(experience.pending_dir(self.actor).exists())

    def test_renamed_selected_history_remains_resolvable_without_text_in_the_index(self):
        turn = self.save("今天我完成了陶杯。")
        job = json.loads(next(experience.pending_dir(self.actor).glob("*.json")).read_bytes())
        self.assertTrue(history.rename_history_file(self.actor,self.thread,"renamed"))
        self.assertTrue(history.rename_history_file(self.actor,"renamed","twice"))
        ref = experience.source_data(job)
        self.assertEqual((ref["history"],ref["source_history_id"],ref["central_grant"]),
                         ("twice",self.thread,self.grant))
        self.assertEqual(history.read_memory_source(Path.cwd(),self.actor,"twice",turn)["text"],ref["text"])

    def test_launcher_handoff_is_removed_from_generic_child_environment(self):
        from kuro_launcher import services
        with patch.object(services, "_experience_token", None), patch.dict(
                os.environ, KURO_PERSONAL_EXPERIENCE_TOKEN="fixture-only"):
            services.claim_experience_handoff()
            self.assertNotIn("KURO_PERSONAL_EXPERIENCE_TOKEN", os.environ.copy())
            self.assertEqual(services._experience_token, "fixture-only")

    def test_source_cutoff_applies_to_the_receipt_time(self):
        cfg = experience.settings()
        cfg["capture"][0]["since"] = "2026-12-11T17:00:00+08:00"
        self.config.write_text(json.dumps(cfg), encoding="utf-8")
        self.assertIsNone(experience.capture_grant(self.actor,self.project,"2026-12-11T08:59:59+00:00"))
        self.assertEqual(experience.capture_grant(self.actor,self.project,"2026-12-11T09:00:00+00:00"),self.grant)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_protected_handoff_survives_fresh_owner_and_is_not_inherited_by_children(self):
        import kuro_dpapi
        from kuro_launcher import services
        protected = Path("fixture.dpapi")
        protected.write_bytes(kuro_dpapi.protect(b"fixture-only", "isolated test"))
        with patch.dict(os.environ, KURO_PERSONAL_EXPERIENCE_TOKEN_FILE=str(protected)), \
             patch.object(services, "_experience_token", None), patch.object(experience, "_host_token", None):
            services.claim_experience_handoff()
            self.assertNotIn("KURO_PERSONAL_EXPERIENCE_TOKEN_FILE", os.environ)
            os.environ["KURO_PERSONAL_EXPERIENCE_TOKEN"] = services._experience_token
            experience.claim_host_credential()
            self.assertNotIn("KURO_PERSONAL_EXPERIENCE_TOKEN", os.environ)
            with experience.client(experience.settings()) as api:
                self.assertEqual(api.headers["X-Memory-Core-Token"],"fixture-only")

    def dialogue(self):
        from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
        agent = BasicMemoryAgent.__new__(BasicMemoryAgent)
        agent._short_term_memory_token_budget = 4200
        agent._short_term_memory_min_recent_messages = 8
        agent._memory_project_id = self.project
        agent.set_memory_from_history(self.actor, self.thread)
        return agent

    def receipt(self, turn, status="no_new_record", **override):
        from uuid import UUID, uuid5
        path = experience.pending_dir(self.actor) / (str(UUID(turn)) + ".json")
        job = json.loads(path.read_bytes())
        source = experience.source_id(job)
        receipt = dict(source_event_id=source, formation_revision=job["revision"],
                       operation_id=str(uuid5(UUID(source), str(job["revision"]))), status=status, outputs=[])
        experience.finish(path, {**receipt, **override})

    def test_interrupt_and_aborted_generations_are_not_assistant_messages(self):
        turn = self.save("只幫我取一個標題")
        history.store_message(self.actor, self.thread, "ai", "incomplete", turn_id=turn,
                              completion="interrupted", project_id=self.project)
        history.store_message(self.actor, self.thread, "system", "[Interrupted by user]")
        self.receipt(turn)
        rows = self.dialogue()._pack_short_term_memory()
        self.assertEqual([(r["role"], r["content"]) for r in rows], [("user", "只幫我取一個標題")])

    def test_granted_work_is_scoped_short_term_dialogue_not_a_local_fact(self):
        text, answer = "標題請用「晨星」開頭。", "晨星共研"
        agent = self.dialogue()
        turn = self.save(text)
        agent._memory_turn_id = turn
        agent._add_message(text, "user")
        agent._add_message(answer, "assistant")
        history.store_message(self.actor, self.thread, "ai", answer, turn_id=turn, completion="complete",
                              project_id=self.project)
        self.assertEqual([m["content"] for m in agent._pack_short_term_memory()], [text, answer])
        self.receipt(turn)
        for current in (agent, self.dialogue()):
            self.assertEqual([m["content"] for m in current._pack_short_term_memory()], [text, answer])
            self.assertIn(answer, current._compose_tool_route_text("上一個標題"))
            current._memory_project_id = "other"
            self.assertFalse(current._pack_short_term_memory())
        self.assertTrue(experience.centrally_managed_turn(self.actor, turn))
        self.assertFalse(experience.permits_dialogue("yumi_01", self.thread, self.project, turn))
        self.assertTrue(history.rename_history_file(self.actor, self.thread, "renamed"))
        agent.set_memory_from_history(self.actor, "renamed")
        agent._memory_project_id = self.project
        self.assertEqual([m["content"] for m in agent._pack_short_term_memory()], [text, answer])
        agent.set_memory_from_history(self.actor, history.create_new_history(self.actor))
        self.assertFalse(agent._pack_short_term_memory())

    def test_submitted_experience_is_not_replayed_after_correction_or_exclusion(self):
        text = "昨天我跟朋友吃飯。"
        turn = self.save(text)
        history.store_message(self.actor, self.thread, "ai", "【日文語練習｜jp-old】", turn_id=turn,
                              completion="complete", project_id=self.project)
        agent = self.dialogue()
        self.assertFalse(agent._pack_short_term_memory())
        self.assertIsNone(agent._open_japanese_exercise())
        self.receipt(turn, "committed", outputs=[dict(id="record")])
        self.assertFalse(agent._pack_short_term_memory())
        self.assertNotIn(text, agent._compose_tool_route_text("剛才"))
        for status, updates in (("excluded", {}), ("source_excluded", {}),
                                ("no_new_record", {"operation_id": str(uuid4())}),
                                ("no_new_record", {"outputs": [dict(id="hidden")]})):
            turn = self.save("保護被排除的來源")
            self.receipt(turn, status, **updates)
            self.assertFalse(self.dialogue()._pack_short_term_memory())

    def test_reformation_invalidates_cached_work_without_switching_threads(self):
        turn = self.save("請整理標題")
        self.receipt(turn)
        agent = self.dialogue()
        self.assertTrue(agent._pack_short_term_memory())
        experience.reform_empty(self.actor, self.thread, turn, 1)
        self.assertFalse(agent._pack_short_term_memory())
        self.receipt(turn, "committed", outputs=[dict(id="formed")])
        self.assertFalse(agent._pack_short_term_memory())

    def test_no_other_history_for_immediate_reference(self):
        agent = self.dialogue()
        with patch("open_llm_vtuber.agent.agents.basic_memory_agent.format_past_conversations_for_prompt",
                   return_value="UNRELATED") as snippets:
            self.assertNotIn("UNRELATED", agent._format_relevant_memory_prompt("上一則題目是什麼？"))
            snippets.assert_not_called()
            self.assertIn("UNRELATED", agent._format_relevant_memory_prompt("上次其他討論提過什麼？"))
