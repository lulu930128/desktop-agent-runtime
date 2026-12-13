"""Exercise the Qt owner's YAML -> runtime path with synthetic local roles."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest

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
        write_yaml_file(root/"conf.yaml", {})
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
        write_yaml_file(self.root/"conf.yaml", dict(character_config=dict(agent_config=base)))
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

    def test_an_unknown_error_is_not_forwarded_to_status(self):
        for raw in ("provider info", None, {}, ["invalid_profile"]):
            self.assertEqual(profile_issue(dict(status="unavailable", reason=raw)), "startup_failed")
        self.assertEqual(profile_issue({"status":"ready"}), "")
