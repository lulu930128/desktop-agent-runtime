"""Read-only check of the two deployed profiles. No generated YAML or service calls."""
from pathlib import Path
from types import SimpleNamespace
import unittest
import json

from kuro_launcher.config import load_config
from kuro_launcher.agent_profiles import read_agents, compose_profile


ROOT = Path(__file__).resolve().parents[1]


class DesktopToolParity(unittest.TestCase):
    @unittest.skipUnless((ROOT / "Open-LLM-VTuber/mcp_servers.json").exists(), "private registry not installed")
    def test_registered_memory_is_read_only(self):
        from open_llm_vtuber.mcpp.server_registry import HTTP_ENDPOINTS, HTTP_READ_TOOLS, HTTP_SERVER_NAMES
        path = ROOT / "Open-LLM-VTuber/mcp_servers.json"
        service = json.loads(path.read_text("utf8"))["mcp_servers"]["memory-core"]
        self.assertEqual(service["url"], HTTP_ENDPOINTS["memory-core"])
        self.assertEqual(service["expected_name"], HTTP_SERVER_NAMES["memory-core"])
        self.assertIs(service["require_read_only"], True)
        self.assertCountEqual(service["allowed_tools"], HTTP_READ_TOOLS["memory-core"])

    @unittest.skipUnless((ROOT / "desktop_agents.yaml").exists(), "private desktop profiles not installed")
    def test_effective_mcp_catalog(self):
        cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
        bindings = read_agents(cfg.root)
        catalogs = []
        for actor, file in (("kuro_01", "kuro.yaml"), ("yumi_01", "yumi.yaml")):
            with self.subTest(actor=actor):
                self.assertIn(actor, cfg.core_schedule_mcp_agents)
                profile = SimpleNamespace(yaml_path=cfg.characters_dir / file)
                _, role = compose_profile(cfg, profile, SimpleNamespace(path=None), bindings[actor],
                                          "normal", cfg.openai_default_model)
                basic = role["agent_config"]["agent_settings"]["basic_memory_agent"]
                self.assertIs(basic["use_mcpp"], True)
                servers = basic["mcp_enabled_servers"]
                self.assertEqual(servers.count("kuro-schedule"), 1)
                self.assertIn("kuro-web", servers)
                self.assertIn("memory-core", servers)
                self.assertFalse({"time", "ddg-search"}.intersection(servers))
                self.assertEqual(len(servers), len(set(servers)))
                catalogs.append(set(servers))
        self.assertEqual(len(catalogs), 2)
        self.assertEqual(catalogs[0], catalogs[1])
