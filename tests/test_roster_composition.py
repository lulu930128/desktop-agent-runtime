"""Exercise the Qt owner's YAML -> runtime path with synthetic local roles."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import launcher_qt  # noqa: F401
from kuro_launcher.agent_profiles import profile_issue
from kuro_launcher.qt_controller import QtLauncherController
from kuro_launcher.utils import read_yaml_file, write_yaml_file


class FileProfiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = root = Path(directory.name)
        self.settings = NS(
            root=root, characters_dir=root/"characters", projects_dir=root/"projects",
            runtime_conf_path=root/"runtime.yaml", open_llm_dir=root,
            llm_host="127.0.0.1", llm_port=0, tts_host="127.0.0.1", tts_port=0,
            bridge_translate_url="", startup_character="start", startup_project="",
            tts_mode="central", voice_ids={}, llm_provider_env="PROBE_PROVIDER",
            llm_default_provider="openai_llm", openai_model_env="PROBE_MODEL",
            openai_default_model="other", openai_temp_env="PROBE_TEMPERATURE",
            openai_inject_key_env="PROBE_INJECT", openai_api_key_env="PROBE_KEY",
            openai_fallback_key_env="PROBE_OTHER",
        )
        self.settings.characters_dir.mkdir()
        self.settings.projects_dir.mkdir()
        self.owners = ["start", "mira_local", "duplicate", "broken", "invalid", "unreadable"]
        self.base = dict(
            system_config=dict(conf_version="v1", config_alts_dir="characters"),
            character_config=dict(asr_config=dict(asr_model="whisper"),
                                  tts_config=dict(tts_model="edge_tts"), vad_config={},
                                  tts_preprocessor_config=dict(remove_special_char=False,
                                      translator_config=dict(translate_audio=False, translate_provider="deeplx",
                                                             deeplx=dict(deeplx_target_lang="JA")))))
        write_yaml_file(root/"conf.yaml", self.base)
        write_yaml_file(root/"desktop_agents.yaml", dict(version=1, agents=[
            dict(id=k, aliases=[k+"-alias"], local_only=True, headless=True) for k in self.owners
        ]))
        example = Path(__file__).resolve().parents[1]/"docs/guides/examples/mira.yaml"
        for uid in self.owners:
            role = read_yaml_file(example)
            cc = role["character_config"]
            cc["conf_uid"] = uid
            path = self.settings.characters_dir/(uid+".yaml")
            if uid == "duplicate":
                write_yaml_file(path.with_name("second.yaml"), role)
            if uid == "broken":
                cc["persona_package_path"] = "missing/manifest.yaml"
            if uid == "invalid":
                cc["agent_config"]["llm_configs"]["ollama_llm"]["base_url"] = "https://example.invalid/private"
            if uid == "unreadable":
                path.write_text("bad: [\nnot_a_key: hidden_marker: ?", encoding="utf8")
                continue
            write_yaml_file(path, role)

        self.lines = []
        self.c = c = QtLauncherController.__new__(QtLauncherController)
        c.cfg, c.log = self.settings, self.lines.append
        c.current_run_id, c.thinking_power, c.llm_model = None, "normal", "other"
        c.reload_profiles()
        self.project = NS(path=None, display_name="synthetic")

    def test_persona_inputs_belong_only_to_the_selected_role(self):
        from kuro_launcher.runtime_conf import _merge_character

        base = dict(character_config=dict(persona_prompt="old", persona_prompt_path="old.txt",
                                          persona_package_path="other.yaml", avatar="a.png"))
        for own, expected in (
            (dict(persona_package_path="research.yaml", persona_prompt="ignored"),
             dict(persona_package_path="research.yaml")),
            (dict(persona_prompt="local"), dict(persona_prompt="local")),
            ({}, {}),
        ):
            role = _merge_character(base, dict(character_config=own))["character_config"]
            self.assertEqual(role, dict(expected, avatar="a.png"))

    def test_disk_configuration_is_complete_and_partial_failure_is_visible(self):
        c = self.c
        runtime, _ = c._prepare_runtime_profile(c.selected_character(), self.project)
        self.assertIsNotNone(runtime, self.lines)
        doc = read_yaml_file(self.settings.runtime_conf_path)
        self.assertEqual(doc, runtime)
        self.assertEqual(set(doc["desktop_agents"]), {"mira_local"})
        self.assertEqual(set(doc["desktop_aliases"].values()), {"mira_local","start"})
        self.assertEqual(doc["desktop_agent_failures"], {
            "duplicate": "ambiguous_profile", "broken": "invalid_persona",
            "invalid": "invalid_local_provider", "unreadable": "missing_profile",
        })
        peer = doc["desktop_agents"]["mira_local"]
        self.assertNotEqual(peer["launcher_profile_id"], doc["launcher_profile_id"])
        self.assertTrue(peer["headless"] and peer["silent"] and peer["local_only"])
        agent = peer["character_config"]["agent_config"]
        self.assertFalse(agent["agent_settings"]["basic_memory_agent"]["use_mcpp"])
        self.assertEqual(agent["llm_configs"]["ollama_llm"]["model"], "qwen2.5:7b")
        self.assertNotIn("hidden_marker", json.dumps(self.lines))
        self.assertNotIn("example.invalid", json.dumps(doc))

    def test_tools_and_schedule_are_bound_to_the_character_before_generation(self):
        base = dict(agent_settings=dict(basic_memory_agent=dict(
            use_mcpp=True, mcp_enabled_servers=["base-provider"])),
            llm_configs=dict(openai_llm=dict(llm_api_key="SYNTHETIC_UNUSED_VALUE")))
        self.base["character_config"]["agent_config"] = base
        write_yaml_file(self.root/"conf.yaml", self.base)
        self.settings.core_enabled = True
        self.settings.core_schedule_mcp_agents = ("start",)

        def write(uid, tools):
            path = self.settings.characters_dir/(uid+".yaml")
            role = read_yaml_file(path)
            role["character_config"]["agent_config"]["agent_settings"]["basic_memory_agent"] = {
                "llm_provider": "ollama_llm", **tools
            }
            write_yaml_file(path, role)

        def read():
            c = self.c
            runtime, _ = c._prepare_runtime_profile(c.selected_character(), self.project)
            self.assertIsNotNone(runtime, self.lines)
            def basic(profile):
                return profile["character_config"]["agent_config"]["agent_settings"]["basic_memory_agent"]
            return basic(runtime), basic(runtime["desktop_agents"]["mira_local"])

        write("start", {"use_mcpp": True, "mcp_enabled_servers": ["my-provider"]})
        write("mira_local", {"use_mcpp": True, "mcp_enabled_servers": ["my-provider"]})
        first, peer = read()
        self.assertEqual(first["mcp_enabled_servers"], ["my-provider", "kuro-schedule"])
        self.assertEqual(peer["mcp_enabled_servers"], ["my-provider"])
        self.assertNotIn("SYNTHETIC_UNUSED_VALUE", self.settings.runtime_conf_path.read_text(encoding="utf8"))

        write("start", {"use_mcpp": True})
        write("mira_local", {"mcp_enabled_servers": ["my-provider"]})
        first, peer = read()
        self.assertEqual(first["mcp_enabled_servers"], [])
        self.assertFalse(first["use_mcpp"] or peer["use_mcpp"])
        write("start", {})
        write("mira_local", {"use_mcpp": True, "mcp_enabled_servers": ["kuro-schedule"]})
        first, peer = read()
        self.assertFalse(first["use_mcpp"])
        self.assertTrue(peer["use_mcpp"])
        self.assertEqual(peer["mcp_enabled_servers"], ["kuro-schedule"])

    def test_ambiguous_primary_fails_before_writing_runtime_configuration(self):
        c = self.c
        primary = c.selected_character()
        c.character_records["another"] = primary
        self.assertEqual(c._prepare_runtime_profile(primary, self.project), (None,None))
        self.assertFalse(self.settings.runtime_conf_path.exists())

    def corrupt(self, name="start", **updates):
        path = self.settings.characters_dir/(name+".yaml")
        role = read_yaml_file(path)
        role["character_config"].update(updates)
        write_yaml_file(path, role)
        self.c.reload_profiles()

    def test_typed_validation_precedes_generation_and_boot_can_use_a_healthy_peer(self):
        from open_llm_vtuber.config_manager import Config
        c = self.c
        self.corrupt(asr_config={"asr_model": "invalid-sensitive-value"})
        before = b"previous runtime"
        self.settings.runtime_conf_path.write_bytes(before)
        self.assertEqual(c._prepare_runtime_profile(c.selected_character(), self.project), (None, None))
        self.assertEqual(self.settings.runtime_conf_path.read_bytes(), before)
        data, role = c._prepare_runtime_profile(c.selected_character(), self.project, bootstrap=True)
        self.assertEqual(role["conf_uid"], "mira_local")
        self.assertEqual(Config.model_validate(data).character_config.conf_uid, "mira_local")
        self.assertFalse(data["desktop_agents"])
        self.assertEqual(data["desktop_aliases"], {"mira_local-alias":"mira_local"})
        self.assertEqual(data["desktop_agent_failures"]["start"], "invalid_profile")
        self.assertNotIn("invalid-sensitive-value", json.dumps([self.lines, data]))

    def test_missing_startup_does_not_select_an_unregistered_file_or_broken_actor(self):
        c = self.c
        path = self.settings.characters_dir/"start.yaml"
        moved = read_yaml_file(path)
        moved["character_config"]["conf_uid"] = "aaa"
        write_yaml_file(self.settings.characters_dir/"aaa.yaml", moved)
        path.unlink()
        c.reload_profiles()
        self.assertEqual(c.selected_character().conf_uid, "mira_local")
        data, _ = c._prepare_runtime_profile(c.selected_character(), self.project, bootstrap=True)
        self.assertEqual(data["desktop_agent_failures"]["start"], "missing_profile")
        self.assertNotIn("aaa", json.dumps(data["desktop_aliases"]))

    def failed_default(self):
        from kuro_launcher.runtime_lifecycle import RuntimeLifecycle
        c = self.c
        self.corrupt(asr_config={"asr_model": "invalid"})
        self.project.project_id = "p"
        c.project_records, c.selected_project_key = {"p":self.project}, "p"
        c.cfg.bridge_host, c.cfg.bridge_port = "localhost", 2
        c.cfg.logs_dir, c.cfg.llm_url = self.root, "fixture"
        (self.root/"launcher_qt.py").touch()
        c.lifecycle = RuntimeLifecycle(self.root, Mock())
        c.core_runtime = Mock()
        c.start_desktop_services = c.stop_profile = c._preload_profile_voice = c._check_voice_capability = Mock()
        c.launch_pet_electron = Mock()
        c._wait_for_port_closed = c._wait_for_service_ready = Mock(return_value=(True, "ready"))
        (self.root/"kuro_launcher.settings.yaml").write_text("pet_enabled: true\n")
        return c

    def test_cold_start_binds_the_surviving_role_no_inherited_pet_or_history(self):
        c = self.failed_default()
        with patch("kuro_launcher.qt_controller.port_is_open", side_effect=[False,True,False]), \
                patch("kuro_launcher.qt_controller.get_listening_pid_windows", return_value=None), \
                patch("kuro_launcher.qt_controller.start_llm") as start:
            result = c.ensure_profile_running()
        start.assert_called_once()
        self.assertEqual(result["mode"], "fresh-start")
        self.assertTrue(result["history"]["skipped"])
        self.assertEqual(c.selected_character().conf_uid, "mira_local")
        self.assertEqual(c._pending_switch[1], "mira_local")
        self.assertEqual(set(c._presentation_agents()), {"mira_local"})
        c.launch_pet_electron.assert_not_called()

    def test_targeted_start_and_late_listener_never_get_another_actor(self):
        for case in ("explicit", "history", "new", "late_listener"):
            with self.subTest(case):
                c = self.failed_default()
                c._try_hot_switch_profile = Mock()
                ports = [False, True, True] if case == "late_listener" else [True, False]
                with patch("kuro_launcher.qt_controller.port_is_open", side_effect=ports), \
                        patch("kuro_launcher.qt_controller.start_llm") as start, self.assertRaises(RuntimeError):
                    if case == "late_listener":
                        c.ensure_profile_running()
                    else:
                        c.start_profile(_bootstrap=case!="explicit", force_new_history=case=="new",
                                        desired_history_uid="private" if case=="history" else "")
                self.assertEqual(c.selected_character().conf_uid, "start")
                self.assertFalse(self.settings.runtime_conf_path.exists())
                c._try_hot_switch_profile.assert_not_called()
                start.assert_not_called()

    def test_no_healthy_role_has_no_side_effect(self):
        c = self.c
        self.corrupt(persona_package_path="missing/manifest.yaml")
        self.corrupt("mira_local", persona_package_path="missing/manifest.yaml")
        self.assertEqual(c._prepare_runtime_profile(c.selected_character(), self.project, bootstrap=True), (None, None))
        self.assertFalse(self.settings.runtime_conf_path.exists())

    def test_no_local_role_can_dispatch_to_a_nonlocal_agent_implementation(self):
        c = self.c
        path = self.settings.characters_dir/"mira_local.yaml"
        role = read_yaml_file(path)["character_config"]
        role["agent_config"]["conversation_agent_choice"] = "letta_agent"
        self.corrupt("mira_local", agent_config=role["agent_config"])
        data, _ = c._prepare_runtime_profile(c.selected_character(), self.project)
        self.assertEqual(data["desktop_agent_failures"]["mira_local"], "invalid_local_provider")
        self.assertNotIn("mira_local", data["desktop_agents"])

    def test_an_unknown_error_is_not_forwarded_to_status(self):
        for raw in ("provider info", None, {}, ["invalid_profile"]):
            self.assertEqual(profile_issue(dict(status="unavailable", reason=raw)), "startup_failed")
        self.assertEqual(profile_issue({"status":"ready"}), "")
