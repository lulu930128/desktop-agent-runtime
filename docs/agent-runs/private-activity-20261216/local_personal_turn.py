"""Opt-in loopback Ollama smoke through the real scheduler and filesystem MCP."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
LLM = ROOT / "Open-LLM-VTuber"
sys.path[:0] = list(map(str, (ROOT / "tests", ROOT, LLM / "src", LLM)))
from test_private_activity import ActivityTests
from open_llm_vtuber.agent_workspace import author

factory = author.LLMFactory.create_llm


class Loopback(ActivityTests):
    async def test_local(self):
        self.enable_personal(None)
        self.override(patch.object(author.LLMFactory, "create_llm", factory))
        actor = "yumi_01"
        config = self.configs[actor]
        config.local_only = True
        agent = config.character_config.agent_config
        agent.agent_settings.basic_memory_agent.llm_provider = "ollama_llm"
        agent.llm_configs.ollama_llm = SimpleNamespace(model_dump=lambda: dict(
            model="qwen3.5:9b-q4_K_M", temperature=0, work_num_ctx=8192, base_url="http://127.0.0.1:11434/v1"))
        folder = self.space / "Yuki" / "Calendar"
        token = uuid4().hex
        (folder / "input.txt").write_text(token, encoding="utf-8")
        job = await self.desk.execute_authorized(None, dict(
            action="create", operation=uuid4().hex, mode="discuss", actors=[actor], source="crossref",
            reasoning_effort={actor: "off"},
            topic="請實際讀你的 Calendar/input.txt，把內容原樣另存成 Calendar/copy.txt，完成後只報告是否成功。"))
        result = await self.settle(job["job"], polls=30000)
        self.assertFalse(self.host.client_contexts)
        row = result["steps"][0]["result"]
        print(json.dumps(dict(model=row["model"], provider=row["provider"], tools=row["reasoning"]["tools"],
                              usage=row["usage"], requests=len(row["reasoning"]["requests"]))))
        calls = [event["tool"] for event in row["reasoning"]["tools"] if event["ok"] and not event["replay"]]
        self.assertIn("read_personal_file", calls)
        self.assertIn("save_personal_file", calls[calls.index("read_personal_file")+1:])
        self.assertEqual((folder / "copy.txt").read_text(encoding="utf-8"), token)
        self.assertNotIn(token, row["text"])


if __name__ == "__main__":
    from loguru import logger
    logger.remove()
    for key in list(os.environ):
        if key.startswith(("KURO_", "OPENAI_", "OLLAMA_")) or key.lower().endswith("_proxy"):
            del os.environ[key]
    tempfile.tempdir = str(ROOT / ".tmp")
    previous = Path.cwd()
    with tempfile.TemporaryDirectory() as cwd:
        os.chdir(cwd)
        try:
            result = unittest.TextTestRunner().run(unittest.TestSuite([Loopback("test_local")]))
        finally:
            os.chdir(previous)
    sys.exit(not result.wasSuccessful())
