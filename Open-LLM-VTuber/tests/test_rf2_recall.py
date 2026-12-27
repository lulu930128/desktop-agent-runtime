"""RF2 P5. Synthetic scopes, no remote provider, production DB or model required."""
import asyncio
from contextlib import closing
from contextvars import copy_context
import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from test_turn_recall import MemoryCase
from open_llm_vtuber import character_memory_manager as memory, character_memory_sql_index as index
from open_llm_vtuber import conversation_history_index as history, memory_semantics as semantics
from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent, TurnLookup


class Encoder:
    def __init__(self, revision):
        self.revision = revision
        self.calls = []
        self.tokenizer = SimpleNamespace(truncation=128)

    def encode(self, texts):
        self.calls.append(tuple(texts))
        return np.ones((len(texts), 16), dtype="<f4") / 4


class TurnVectors(MemoryCase):
    def setUp(self):
        super().setUp()
        self.read = TurnLookup(self.actor, "current", "coast", "turn")
        self.encoder = Encoder("first")
        for module in (index, history):
            context = patch.object(module, "local_encoder", return_value=self.encoder)
            context.start()
            self.addCleanup(context.stop)
        self.project = memory.memory_namespaces(self.actor, "coast")[-1]

    def write(self, namespace, level, owner, **items):
        store = memory._load_store(namespace)
        for key, overrides in items.items():
            entry = dict(id=key, content="lighthouse", status="active", enabled=True, source="manual",
                         scope_level=level, scope_id=owner, created_at="2026-01-01T00:00:00Z")
            entry.update(overrides)
            store["entries"].append(entry)
        memory._save_store(namespace, store)
        memory._MEMORY_INDEX.refresh(namespace)

    def test_prompt_equivalent_and_distinct_truncations(self):
        self.write(self.actor, "character", self.actor, role={})
        self.write(self.shared, "global_user", "local-user", common={})
        self.write(self.project, "project", "coast", coast={})
        self.encoder.calls.clear()
        with patch("open_llm_vtuber.personal_experience.context", return_value=""):
            for query in ["lighthouse", "lighthouse", "lighthouse " * 100]:
                prompt = BasicMemoryAgent._format_relevant_memory_prompt(SimpleNamespace(), query, lookup=self.read)
                for key in ("role", "common", "coast"):
                    self.assertIn("id=" + key, prompt)
        self.assertEqual(self.encoder.calls[:2], [("lighthouse",)] * 2)
        self.assertEqual(len(self.encoder.calls), 4)
        self.assertNotEqual(self.encoder.calls[2], self.encoder.calls[3])

    def test_batch_merge_authority_scope_and_dates(self):
        self.write(self.actor, "character", self.actor, alpha={}, beta={}, dense=dict(content="reef"),
                   other=dict(content="sand"), denied=dict(save_authorization=None),
                   future=dict(valid_from="2099-01-01T00:00:00Z"), withdrawn=dict(enabled=False),
                   unauthorized_dense=dict(content="sky", save_authorization=None),
                   foreign=dict(scope_id="peer"), expired=dict(valid_to="2026-02-01T00:00:00Z"))
        plan = memory.infer_memory_read_plan("lighthouse")
        with semantics.recall_scope(self.read) as stats:
            hits = memory._MEMORY_INDEX.lookup(self.actor, plan)
            self.assertEqual([(hit.entry["id"], hit.reasons) for hit in hits],
                             [("alpha", ("fts", "vector")), ("beta", ("fts", "vector")),
                              ("dense", ("vector",)), ("other", ("vector",))])
            self.assertEqual(stats["dense_batches"], 1)
            old = memory._MEMORY_INDEX.lookup(self.actor, plan, cutoff="2026-01-02")
            self.assertEqual({h.entry["id"] for h in old}, {"alpha", "beta", "dense", "other", "expired"})
            self.assertEqual(stats["encodes"], 1)
        with patch.object(index, "local_encoder", return_value=None):
            hits = memory._MEMORY_INDEX.lookup(self.actor, plan)
            self.assertEqual([h.entry["id"] for h in hits], ["alpha", "beta"])

    def test_changed_profile_nested_actor_and_cancelled_context(self):
        with closing(sqlite3.connect(":memory:")) as db:
            semantics.vector_schema(db)
            def search(owner=self.actor, encoder=self.encoder, query="same"):
                semantics.vector_hits(db, owner, encoder, query, 0, 5)

            second = Encoder("second")
            with semantics.recall_scope(self.read):
                search()
                search(self.shared)
                search(self.project)
                self.assertEqual(len(self.encoder.calls), 1)
                search(query="linked")
                search(encoder=second)
                search()
                self.encoder.tokenizer.truncation = 64
                search()
                self.encoder.revision = "changed"
                search()
                self.assertEqual(len(second.calls), 1)
                self.assertEqual(len(self.encoder.calls), 5)
                with semantics.recall_scope(TurnLookup("peer", "", "", "turn")):
                    search("peer")
                search()
                self.assertEqual(len(self.encoder.calls), 6)
                copied = copy_context()
            copied.run(search)
            copied.run(search)
            self.assertEqual(len(self.encoder.calls), 8)

    def test_overlap_keeps_shared_queries_separate(self):
        async def recall(actor):
            with semantics.recall_scope(TurnLookup(actor, "", "", "same")):
                with closing(sqlite3.connect(":memory:")) as db:
                    semantics.vector_schema(db)
                    for _ in range(2):
                        await asyncio.sleep(0)
                        semantics.vector_hits(db, self.shared, self.encoder, "topic", 0, 1)
        async def run():
            await asyncio.gather(recall("first"), recall("second"))
        asyncio.run(run())
        self.assertEqual(self.encoder.calls, [("topic",), ("topic",)])
