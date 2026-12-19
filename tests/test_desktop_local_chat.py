import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import launcher_qt  # noqa: F401
from kuro_launcher.local_chat_models import CONTEXT, ORIGIN
from kuro_launcher.qt_web_adapter import QtOwnerAdapter
from kuro_launcher.runtime_conf import build_runtime_conf
from open_llm_vtuber.agent.stateless_llm.ollama_llm import BOOLEAN_IMPORTS, ollama_capability
from open_llm_vtuber.agent.stateless_llm_factory import LLMFactory
from open_llm_vtuber.config_manager.stateless_llm import OllamaConfig


class LocalChat(unittest.IsolatedAsyncioTestCase):
    def test_import_thinking_is_digest_scoped(self):
        info = {"capabilities": ["completion", "thinking"]}
        for name, digest in BOOLEAN_IMPORTS.items():
            self.assertEqual(ollama_capability(name, ORIGIN, info, digest).levels, ("off", "on"))
            self.assertEqual(ollama_capability(name, ORIGIN, info, "f"*64).status, "unknown")
            self.assertEqual(ollama_capability(name, ORIGIN, {}, digest).status, "unknown")

    async def test_qt_to_ollama(self):
        adapter = NS(controller=NS(cfg=NS(openai_models=("remote",))), _binding=lambda actor: None)
        models, _ = QtOwnerAdapter._model_options(adapter, "actor", "remote", "normal")
        self.assertEqual(models, ["remote", *CONTEXT])
        adapter._binding = lambda actor: NS(local_only=True, model="fixed")
        self.assertEqual(QtOwnerAdapter._model_options(adapter, "actor", "fixed", "normal")[0], ["fixed"])
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", TEST_KEY="SYNTHETIC"):
            root = Path(folder)
            (root/"conf.yaml").write_text('{"character_config":{"agent_config":{"llm_configs":{}}}}')
            role = root/"role.yaml"
            role.write_text('{"character_config":{"conf_uid":"kuro","agent_config":{}}}')
            for model, ctx in CONTEXT.items():
                runtime, char = build_runtime_conf(root, role, None, "127.0.0.1", 1, "bridge",
                    "127.0.0.1", 2, "TEST_PROVIDER", "openai_llm", "TEST_MODEL", "remote",
                    "TEMP_KEY", "INJECT_FLAG", "TEST_KEY", "TEST_OTHER", openai_model_override=model)
                self.assertNotIn("SYNTHETIC", json.dumps(runtime))
                agent = char["agent_config"]
                provider = agent["agent_settings"]["basic_memory_agent"]["llm_provider"]
                self.assertEqual(provider, "ollama_llm")
                config = OllamaConfig.model_validate(agent["llm_configs"][provider])
                llm = LLMFactory.create_llm(provider, **config.model_dump())
                try:
                    self.assertEqual(llm.model, model)
                    self.assertEqual(llm.desktop_context, ctx)
                    self.assertEqual(llm._local_catalog, ORIGIN + "/api/tags")
                finally:
                    await llm.client.close()
