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
