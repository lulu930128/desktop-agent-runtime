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
    for profile in (local_encoder, local_reranker):
        assert profile.status()["state"] == "loaded"
        os.environ[profile.env] = ""
        assert profile.status()["state"] == "off"


class Release(unittest.TestCase):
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
            for cmd, rc in [([__file__],0), (["-c","raise SystemExit(3)"],3),
                            (["-c","import os; os._exit(7)"],7), ([__file__],0)]:
                self.assertEqual(subprocess.call([sys.executable,"-B",*cmd], cwd=root, env=env),rc)
                self.assertEqual(before, hashes())
            self.assertNotIn("clean_cache", (vt / "run_server.py").read_text(encoding="utf8"))


if __name__ == "__main__":
    probe()
