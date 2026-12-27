"""Both TTS writers must keep their defaults inside the loaded checkout."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Open-LLM-VTuber" / "src"))
from open_llm_vtuber.conversations import conversation_utils as pipeline
from open_llm_vtuber.tts import gpt_sovits_tts as sovits


class TTSLogPaths(unittest.TestCase):
    def assert_paths(self, base):
        self.assertEqual(pipeline._tts_pipeline_log_path(), base / "tts_pipeline.jsonl")
        self.assertEqual(sovits._debug_dump_paths(), (
            base / "tts_params_dump.jsonl", base / "tts_response_dump.jsonl",
        ))

    def setUp(self):
        self.addCleanup(os.chdir, Path.cwd())
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("KURO_LAUNCHER_LOGS_DIR", None)

    def test_default_from_repo(self):
        os.chdir(ROOT)
        with patch.object(Path, "mkdir"):
            self.assert_paths(ROOT / "launcher_logs")

    def test_default_from_server(self):
        os.chdir(ROOT / "Open-LLM-VTuber")
        with patch.object(Path, "mkdir"):
            self.assert_paths(ROOT / "launcher_logs")

    def test_default_from_parent(self):
        os.chdir(ROOT.parent)
        with patch.object(Path, "mkdir"):
            self.assert_paths(ROOT / "launcher_logs")

    def test_explicit_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "custom"
            os.environ["KURO_LAUNCHER_LOGS_DIR"] = f"  {base}  "
            self.assert_paths(base)
            self.assertTrue(base.is_dir())

    def test_isolated_checkout(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp).resolve() / "isolated"
            os.environ["KURO_LAUNCHER_LOGS_DIR"] = "  "
            with patch.object(pipeline, "__file__", checkout / Path(pipeline.__file__).relative_to(ROOT)), \
                 patch.object(sovits, "__file__", checkout / Path(sovits.__file__).relative_to(ROOT)):
                self.assert_paths(checkout / "launcher_logs")
            self.assertTrue((checkout / "launcher_logs").is_dir())

    def test_explicit_tts_writers_keep_their_own_undated_paths(self):
        from kuro_launcher import log_lifecycle
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "logs"
            os.environ["KURO_LAUNCHER_LOGS_DIR"] = str(base)
            with patch.object(log_lifecycle, "SPOOL", Path(tmp) / "offline"):
                for path in (pipeline._tts_pipeline_log_path(), *sovits._debug_dump_paths()):
                    with log_lifecycle.append(path) as stream:
                        stream.write("{}\n")
                    self.assertEqual(path.parent, base)
                    self.assertEqual(path.read_text("utf8"), "{}\n")
