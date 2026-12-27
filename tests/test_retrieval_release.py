import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from kuro_launcher.memory_profiles import PROFILES, configure_memory_profiles


def probe():
    import sqlite3
    from open_llm_vtuber.memory_semantics import local_encoder, vector_schema, put_vector, vector_hits
    from open_llm_vtuber.memory_rerank import local_reranker
    db = sqlite3.connect(":memory:")
    vector_schema(db)
    for profile in (local_encoder, local_reranker):
        assert profile.status()["state"] == "pending"
    for actor, topic in (("kuro_01", "a kitten playing with yarn"), ("yumi_01", "a train leaving the station")):
        docs = ["cloud databases and disk storage", topic]
        encoder = local_encoder()
        for i, vector in enumerate(encoder.encode(docs)):
            put_vector(db, actor, str(i), encoder, vector)
        hits = vector_hits(db, actor, encoder, topic, -1, 2)
        scores = local_reranker().score(topic, docs)
        assert max(hits, key=hits.get) == "1" and scores[1] > scores[0]
        print(actor, hits, scores)
    from open_llm_vtuber.memory_profile import check_retrieval
    assert all(row["retrieved"] and row["ranked"] for row in check_retrieval(["kuro_01","yumi_01"]).values())
    for profile in (local_encoder, local_reranker):
        assert profile.status()["state"] == "loaded"
        os.environ[profile.env] = ""
        assert profile.status()["state"] == "off"


def exercise_server(mode):
    from types import SimpleNamespace
    from unittest.mock import Mock, patch
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"))
    with patch("upgrade_codes.upgrade_manager.UpgradeManager"):
        import run_server as server
    from src.open_llm_vtuber.tts.tts_interface import TTSInterface
    config = SimpleNamespace(system_config=SimpleNamespace(enable_proxy=False, host="localhost", port=0))
    async def initialize():
        audio = Path(TTSInterface.generate_cache_file_name(None))
        audio.write_bytes(b"fixture")
        if mode == "abort":
            os._exit(7)
        if mode == "fail":
            raise ValueError("fixture")
    fake = Mock()
    fake.initialize = initialize
    with patch.multiple(server, init_logger=Mock(), get_version=Mock(), check_frontend_submodule=Mock(),
                        read_yaml=Mock(), validate_config=Mock(return_value=config),
                        WebSocketServer=Mock(return_value=fake)), patch.object(server.uvicorn,"run") as serve:
        server.run("INFO")
        serve.assert_called_once()


class Release(unittest.TestCase):
    def test_override_and_failure(self):
        from unittest.mock import patch
        from open_llm_vtuber.memory_profile import LocalProfile
        from open_llm_vtuber.memory_rerank import LocalRelevance
        from kuro_launcher.memory_support import ensure_character_memory_root
        from kuro_launcher.memory_profiles import RERANKER
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {RERANKER:directory}):
            root = Path(directory)
            ensure_character_memory_root(root)
            self.assertEqual(os.environ[RERANKER],directory)
            for name in ("model_quint8_avx2.onnx","tokenizer.json"):
                (root / name).write_bytes(b"corrupt")
            profile = LocalProfile("RERANKER",LocalRelevance)
            self.assertIsNone(profile())
            self.assertEqual(profile.status()["state"],"failed")

    def test_cold(self):
        vt = Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "cache").mkdir()
            sentinel = root / "cache/keep"
            sentinel.write_bytes(b"keep")
            for name in PROFILES.values():
                shutil.copytree(vt / "models/retrieval" / name, root / "models/retrieval" / name)
            def hashes():
                return {p: hashlib.sha256(p.read_bytes()).digest() for p in root.rglob("*") if p.is_file()}
            before = hashes()
            env = {k:v for k,v in os.environ.items() if k not in PROFILES}
            configure_memory_profiles(env, root)
            for cmd, rc in [([__file__],0), ([__file__,"fail"],1),
                            ([__file__,"normal"],0), ([__file__],0)]:
                self.assertEqual(subprocess.call([sys.executable,"-B",*cmd], cwd=root, env=env),rc)
                self.assertEqual(before, hashes())
            self.assertEqual(subprocess.call([sys.executable,"-B",__file__,"abort"], cwd=root, env=env),7)
            audio, = (root / "cache").glob("tts-*.wav")
            self.assertEqual(audio.read_bytes(), b"fixture")
            audio.unlink()
            self.assertEqual(before, hashes())
            self.assertNotIn("clean_cache", (vt / "run_server.py").read_text(encoding="utf8"))


if __name__ == "__main__":
    if len(sys.argv)>1:
        exercise_server(sys.argv[1])
    else:
        probe()
