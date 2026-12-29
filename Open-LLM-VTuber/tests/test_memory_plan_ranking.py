"""Labelled same-term retrieval using only MemoryCase's temporary owners."""
from contextlib import nullcontext
from unittest.mock import patch

from test_turn_recall import MemoryCase
from open_llm_vtuber import character_memory_manager as memory
from open_llm_vtuber import character_memory_sql_index as index
from open_llm_vtuber.character_memory_retriever import estimate_tokens


LABELS = (
    ("珊瑚 專案", "reef", "reef-design"),
    ("珊瑚 專案", "lagoon", "lagoon-design"),
    ("海風 偏好", "reef", "tea"),
    ("海風 偏好", "lagoon", "tea"),
    ("島嶼 稱呼", "reef", "name"),
    ("燈塔 規則", "reef", "limit"),
    ("北港 鐘聲", "reef", "port"),
    ("月相 日曆", "reef", "current"),
    ("截至 2025-05-02 月相 日曆", "reef", "former"),
)


class Synonyms:
    revision = "synthetic"

    def encode(self, texts):
        import numpy as np
        vectors = {"coastal navigation beacon": [1, 0, 0],
                   "lighthouse": [.96, .28, 0], "seaside marker": [.8, .6, 0]}
        return np.asarray([vectors.get(t, [0, 0, 1]) for t in texts], dtype="<f4")


class PlanRanking(MemoryCase):
    def setUp(self):
        super().setUp()
        groups = {}

        def add(key, text, kind="fact", level="character", owner=None, **extra):
            namespace = self.actor
            if level == "global_user":
                namespace, owner = self.shared, "local-user"
            if level == "project":
                namespace = memory.memory_namespaces(self.actor, owner)[-1]
            row = dict(id=key, content=text, scope_level=level, scope_id=owner or self.actor,
                       memory_type=kind, enabled=True, source="manual", status="active",
                       created_at="2025-01-01T00:00:00Z")
            row.update(extra)
            groups.setdefault(namespace, []).append(row)

        for project in ("reef", "lagoon"):
            add(project+"-design", "珊瑚 專案 保存原圖", "project_decision", "project", project)
            add(project+"-tea", "海風 偏好 紅茶", "preference", "project", project)
        for i in range(7):
            add(f"a{i}", f"珊瑚 專案 草稿{i}", "project_state")
            add(f"b{i}", f"海風 偏好 筆記{i}", "fact", "global_user")
        add("tea", "海風 偏好 無糖綠茶", "preference", "global_user")
        add("name", "島嶼 稱呼 阿星", "identity", "global_user")
        add("alias", "島嶼 稱呼 舊例", "fact", "global_user")
        add("limit", "燈塔 規則 保留說明", "boundary")
        add("guide", "燈塔 規則 範例")
        add("port", "北港 鐘聲 黃昏響起", "fact", "global_user")
        add("brief", "北港", "instruction")
        add("coast", "coastal fashion", "instruction")
        add("light", "lighthouse", "fact", "global_user")
        add("marker", "seaside marker")
        add("long", "dawn " + "長" * 240, "instruction")
        add("short", "dawn brief")
        for i in range(10):
            add(f"noise{i}", "雲朵 規則", "fact")
        add("wanted", "雲朵 規則", "boundary")
        add("former", "月相 日曆 舊版", status="superseded", valid_to="2025-06-01T00:00:00Z")
        add("current", "月相 日曆 新版", valid_from="2025-06-01T00:00:00Z")
        for key, flags in (
            ("denied", dict(save_authorization=None)),
            ("disabled", dict(enabled=False)),
            ("expired", dict(valid_to="2025-01-10T00:00:00Z")),
            ("unknown", dict(source="tool")),
        ):
            add(key, "海風 偏好", "preference", "global_user", **flags)
        for namespace, rows in groups.items():
            store = memory._load_store(namespace)
            store["entries"].extend(rows)
            memory._save_store(namespace, store)

    def test_labels_and_budget(self):
        for route in ("sql", "canonical"):
            disabled = patch.object(memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError)
            with disabled if route == "canonical" else nullcontext():
                for query, project, label in LABELS:
                    with self.subTest(route=route, label=label):
                        rows = memory.list_character_memories(
                            self.actor, project_id=project, query_text=query, max_entries=5, token_budget=60)
                        ids = [row["id"] for row in rows]
                        self.assertLessEqual(sum(estimate_tokens(row["content"])+8 for row in rows), 60)
                        self.assertFalse({"denied", "disabled", "expired", "unknown"}.intersection(ids))
                        self.assertTrue(all(row["scope_level"] != "project" or row["scope_id"] == project
                                            for row in rows))
                        self.assertEqual(ids[0], label)

    def test_prompt_and_plan_override(self):
        plan = memory.infer_memory_read_plan("海風 偏好", max_entries=1)
        for route in ("sql", "canonical"):
            disabled = patch.object(memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError)
            with disabled if route == "canonical" else nullcontext():
                for scopes, kinds, expected in (
                    (["project", "global_user"], ["preference"], "reef-tea"),
                    (["global_user", "project"], ["preference"], "tea"),
                    (["global_user", "project"], ["fact"], "b0"),
                ):
                    override = memory.replace(plan, scope_priority=scopes, memory_types=kinds)
                    prompt = memory.format_character_memories_for_prompt(
                        self.actor, project_id="reef", read_plan=override, max_entries=1)
                    self.assertIn("id="+expected+"]", prompt)

    def test_shortlist_and_budget_including_first_entry(self):
        for route in ("sql", "canonical"):
            disabled = patch.object(memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError)
            with disabled if route == "canonical" else nullcontext():
                def query(text, budget):
                    return [r["id"] for r in memory.list_character_memories(
                        self.actor, query_text=text, max_entries=1, token_budget=budget)]
                self.assertEqual(query("雲朵 規則", 50), ["wanted"])
                self.assertEqual(query("dawn", 0), [])
                self.assertEqual(query("dawn", 15), ["short"])
                self.assertEqual(query("dawn", 120), ["long"])

    def test_strong_semantic_synonym_beats_weak_word_match(self):
        with patch.object(index, "local_encoder", return_value=Synonyms()):
            result = memory.list_character_memories(self.actor, query_text="coastal navigation beacon")
            self.assertEqual([e["id"] for e in result], ["light", "marker", "coast"])
