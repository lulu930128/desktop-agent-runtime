"""Project read modes and effective dates over isolated synthetic memory stores."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

from test_turn_recall import MemoryCase
from open_llm_vtuber import character_memory_manager as memory
from open_llm_vtuber import character_memory_sql_index as index
from open_llm_vtuber.character_memory_repository import MemoryVisibility


class ScopedFacts(MemoryCase):
    def setUp(self):
        super().setUp()
        self.project = "reef"
        self.project_store = memory.memory_namespaces(self.actor, self.project)[-1]

    def record(self, key, text, level="character", **extra):
        owner = {"character": self.actor, "global_user": "local-user", "project": self.project,
                 "thread": "h"}[level]
        return dict(dict(id=key, scope_level=level, scope_id=owner, content=text, status="active",
                         enabled=True, source="manual", created_at="2026-01-01T00:00:00+08:00"), **extra)

    def write(self, namespace, *entries):
        store = memory._load_store(namespace)
        store["entries"].extend(entries)
        memory._save_store(namespace, store)

    def paths(self, check):
        for source in ("index", "canonical"):
            with self.subTest(source=source):
                forced = patch.object(memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError)
                with forced if source == "canonical" else nullcontext():
                    check()

    def rows(self, query="", **opts):
        return [e["id"] for e in memory.list_character_memories(self.actor, project_id=self.project,
                 history_uid="h", query_text=query, **opts)]

    def test_scope_restricts_seeds_and_followups_before_prompt_selection(self):
        from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent
        self.write(self.shared,
                   self.record("global-seed", "海景公寓的訂單為 BK-100。", "global_user"),
                   self.record("global-value", "DX-123 合計 1800 元。", "global_user"))
        self.write(self.actor,
                   self.record("role-value", "BK-100 合計 7800 元。"),
                   self.record("role-seed", "山城旅館的訂單為 DX-123。"))
        self.write(self.project_store,
                   self.record("project-seed", "海景公寓的訂單為 AZ-321。", "project"),
                   self.record("project-value", "AZ-321 合計 2100 元。", "project"))
        lookup = SimpleNamespace(actor=self.actor, project=self.project, history="h")
        sea, hill = "海景公寓花了多少錢？", "山城旅館花了多少錢？"

        def ask(mode, question):
            return BasicMemoryAgent._format_relevant_memory_prompt(
                SimpleNamespace(project_memory=mode), question, lookup=lookup)

        def check():
            self.assertEqual(ask("role", sea), "")
            self.assertEqual(ask("personal", hill), "")
            self.assertIn("BK-100", ask("personal", sea))
            self.assertNotIn("7800", ask("personal", sea))
            self.assertIn("DX-123", ask("role", hill))
            self.assertNotIn("1800", ask("role", hill))
            self.assertIn("2100", ask("project", sea))
            self.assertNotIn("BK-100", ask("project", sea))
            self.assertEqual(self.rows(hill), ["role-seed", "global-value"])
            self.assertEqual(self.rows(allowed_scope="character"), ["role-value", "role-seed"])
            self.assertFalse(self.rows(allowed_scope="none"))

        self.paths(check)

    def test_legacy_store_scope_and_dates_precede_lexical_and_vector_limits(self):
        # Old character stores can contain entries at several scope levels.
        entries = [self.record(f"a{i:03}", "lighthouse", "global_user") for i in range(100)]
        entries.extend(self.record(f"b{i:03}", "lighthouse", valid_from="",
                                   created_at="2099-01-01T00:00:00+08:00") for i in range(20))
        entries.extend([self.record("other", "lighthouse", "project", scope_id="other"),
                        self.record("project", "lighthouse", "project"),
                        self.record("thread", "lighthouse", "thread"),
                        self.record("z", "lighthouse")])
        self.write(self.actor, *entries)
        self.assertEqual(self.rows("lighthouse", max_entries=1, allowed_scope="character"), ["z"])
        self.assertEqual(self.rows("lighthouse", max_entries=1, allowed_scope="project"), ["project"])
        self.assertEqual(self.rows("lighthouse", max_entries=1, allowed_scope="thread"), ["thread"])

        import numpy as np
        # All candidates tie. A post-limit filter would remove the entire shortlist.
        encoder = SimpleNamespace(revision="test", encode=lambda texts: np.ones((len(texts), 32), dtype="<f4"))
        with patch.object(index, "local_encoder", return_value=encoder):
            hits = memory._MEMORY_INDEX.lookup(self.actor, memory.infer_memory_read_plan("coastal", max_entries=1),
                                               visibility=MemoryVisibility(allowed_scope="character"))
            self.assertEqual([(h.entry["id"], h.reasons) for h in hits], [("z", ("vector",))])

    def test_empty_effective_date_uses_creation_on_both_hops(self):
        self.write(self.actor, self.record("seed", "青空小組的聯絡人是「美咲」。"),
                   self.record("value", "美咲住在名古屋。", valid_from="",
                               created_at="2026-03-04T10:00:00+08:00"))

        def check():
            self.assertEqual(self.rows("截至 2026-02-01 青空小組聯絡人住哪裡？"), ["seed"])
            self.assertEqual(self.rows("截至 2026-03-04 青空小組聯絡人住哪裡？"), ["seed", "value"])
            self.assertEqual(self.rows("截至 2026-02-01 名古屋"), [])
            self.assertEqual(self.rows("截至 2026-03-04 名古屋"), ["value"])

        self.paths(check)

    def test_direct_lookup_honors_dates_outside_ranking_text(self):
        self.write(self.actor, self.record("later", "lighthouse", valid_from="",
                                           created_at="2026-03-04T10:00:00+08:00"))
        for day in ("2026-02-01", "2026-02-30"):
            plan = memory.infer_memory_read_plan("lighthouse " + "x " * 510 + "as of " + day)
            self.assertNotIn(day, plan.query_text)
            self.assertEqual(memory._MEMORY_INDEX.lookup(self.actor, plan), [])
            self.assertEqual(self.rows(read_plan=plan), [])
        plan = memory.MemoryReadPlan(query_text="lighthouse as of 2026-02-01")
        self.assertEqual(memory._MEMORY_INDEX.lookup(self.actor, plan), [])

    def test_invalid_or_future_dates_never_become_current(self):
        self.write(self.actor,
                   self.record("future", "lighthouse", valid_from="", created_at="2099-01-01T00:00:00Z"),
                   self.record("badstart", "lighthouse", valid_from="2026-02-30T00:00:00+08:00"),
                   self.record("badend", "lighthouse", valid_to="unknown"),
                   self.record("badcreated", "lighthouse", valid_from=None, created_at=0),
                   self.record("legacy", "lighthouse", valid_from="", created_at=None),
                   self.record("live", "lighthouse", created_at="2026-01-01T12:34:56"),
                   self.record("past", "lighthouse", valid_from="2026-01-01T23:59:59+08:00",
                               valid_to="2026-01-03T00:00:00+08:00", enabled=False, status="superseded"))

        def check():
            self.assertCountEqual(self.rows("lighthouse"), ["legacy", "live"])
            self.assertCountEqual(self.rows(), ["legacy", "live"])
            self.assertCountEqual(self.rows("lighthouse", historical=True), ["legacy", "live", "past"])
            self.assertCountEqual(self.rows("lighthouse as of 2026-01-01"), ["live", "past"])
            self.assertEqual(self.rows("lighthouse as of 2026-01-03"), ["live"])
            self.assertEqual(self.rows("lighthouse as of 2026-02-30"), [])
            self.assertIn("future", self.rows(enabled_only=False))

        self.paths(check)
