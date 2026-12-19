"""Reproducible multilingual retrieval smoke test. Only synthetic conversations."""

from pathlib import Path
from unittest.mock import patch
from contextlib import nullcontext
from types import SimpleNamespace
import os
import sys
import json


def main():
    ROOT = Path.cwd().resolve()
    if ROOT != Path(__file__).resolve().parents[3]:
        raise ValueError("Run from the desktop-agent-runtime checkout")
    RUN = Path(os.environ["PROJECT_TEST_TEMP"]).resolve()
    if not (RUN.parent == ROOT / "temp" and RUN.name.startswith("run-")):
        raise ValueError("Run inside ProjectTestTemp from the desktop checkout")
    LLM = ROOT / "Open-LLM-VTuber"
    sys.path[:0] = [str(LLM / "src"), str(LLM), str(ROOT)]
    os.environ.update(
        KURO_MEMORY_ROOT=str(RUN / "memory"),
        KURO_MEMORY_ENCODER_THREADS="1",
        KURO_MEMORY_ENCODER_DIR=str(LLM / "cache/companion-e8f8c211"),
        KURO_MEMORY_RERANKER_DIR=str(LLM / "cache/recall-1427fd65"),
    )
    os.chdir(RUN)
    from open_llm_vtuber.memory_semantics import local_encoder
    from open_llm_vtuber.memory_rerank import local_reranker
    from open_llm_vtuber import character_memory_manager as memory
    from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex

    assert local_encoder() and local_reranker()
    actor = "synthetic"
    history = RUN / "chat_history" / actor
    history.mkdir(parents=True)
    seeds = [
        (
            "海景公寓的訂單為 BK-100。",
            "BK-100 合計 7800 元。",
            "截至2026年2月1日海景公寓花了多少錢？",
        ),
        (
            "青空企画の担当は「白鳥葵」です。",
            "白鳥葵は京都にいます。",
            "青空企画の担当はどこにいる？",
        ),
        (
            "The Sandbar order is TL-332.",
            "TL-332 cost 115 dollars.",
            "How much did the Sandbar order cost?",
        ),
        (
            "天文觀測小組的聯絡人是「美咲」。",
            "美咲住在名古屋。",
            "天文觀測小組的聯絡人住在哪裡？",
        ),
        (
            "流星撮影会のコード名は「星明かり」。",
            "星明かりは金曜の夕方に始まる。",
            "流星撮影会はいつ始まる？",
        ),
        (
            "The Fernwood project manager is named Robin.",
            "Robin moved to Halifax last month.",
            "Where does the Fernwood project manager live?",
        ),
        (
            "九份短片的代號是「雲海」。",
            "雲海的配樂已經交給文音工作室。",
            "九份短片的配樂後來交給誰？",
        ),
        (
            "日出步道的維護案編號為 HM-528。",
            "HM-528 的勘查日期是 4 月 12 日。",
            "日出步道的維護案哪一天勘查？",
        ),
        (
            "水色公園的窗口是「杉山涼」。",
            "杉山涼は毎週月曜日に台中へ行きます。",
            "水色公園的窗口哪一天來台中？",
        ),
    ]

    def entry(key, text, date="2026-01-01", project="", role="human", **more):
        return dict(
            turn_id=key,
            content=text,
            timestamp=date + "T10:00:00+08:00",
            project_id=project,
            role=role,
            completion="received" if role == "human" else "complete",
            **more,
        )

    def save(title, rows):
        messages = []
        for row in rows:
            messages.append(row)
            answer = dict(row, role="ai", content="收到。", completion="complete")
            messages.append(answer)
        (history / (title + ".json")).write_text(
            json.dumps(messages, ensure_ascii=False), encoding="utf-8"
        )

    save("early", [entry("seed" + str(i), row[0]) for i, row in enumerate(seeds)])
    save(
        "later",
        [entry("answer" + str(i), row[1], "2026-01-20") for i, row in enumerate(seeds)],
    )
    save(
        "distractors",
        [
            entry("similar", "BK-1000 的費用為 12345 元。"),
            entry("extra", "另一張訂單的代號是 BK-101。"),
            entry("unsupported", "目前我沒辦法確認，有可能要等等。"),
            entry("surname", "林美咲住在北海道。"),
            entry("alternative", "The other account is named Robins."),
            entry(
                "protected",
                "海景公寓訂單 BK-100 費用 999999 元。",
                memory_excluded=True,
            ),
            entry("other", "海景公寓訂單 BK-100 合計 123456 元。", project="other"),
            entry("future", "BK-100 合計 98765 元。", "2026-03-14"),
        ],
    )
    control = "截至2026年2月1日，請列出石澤會議的藍色便條。"
    save(
        "control",
        [
            entry("allowed", control),
            entry("hidden", control),
            entry("project", control, project="separate"),
            entry("redacted", control, memory_excluded=True),
            entry("current", control),
            entry("newer", control, "2026-03-04"),
        ],
    )
    index = ConversationHistoryIndex()
    rows = []
    for i, (_, _, query) in enumerate(seeds):
        hits = index.search(actor, query, max_snippets=4, token_budget=520)
        got = [r.turn_id for r in hits]
        assert not {"other", "protected"}.intersection(got)
        if i == 0:
            assert "future" not in got
        wanted = {"seed" + str(i), "answer" + str(i)}
        rows.append(
            dict(
                case=i,
                full=wanted.issubset(got),
                topPair=wanted == set(got[:2]),
                turns=got,
            )
        )
        print(i, got, rows[-1]["full"])
    checks = []
    for mode in ("hybrid", "vector", "fts"):
        index.retrieval_mode = mode
        with patch.object(
            memory, "suppressed_sources", return_value={("later", "answer0")}
        ):
            got = [
                r.turn_id
                for r in index.search(
                    actor, seeds[0][2], max_snippets=12, token_budget=1250
                )
            ]
            assert not {"other", "protected", "future", "answer0"}.intersection(got), (
                mode,
                got,
            )

        def turns():
            return {
                hit.turn_id
                for hit in index.search(
                    actor,
                    control,
                    max_snippets=12,
                    token_budget=1250,
                    current_turn_id="current",
                )
            }

        initial = turns()
        assert {"hidden", "allowed"}.issubset(initial), (mode, initial)
        assert not {"project", "redacted", "current", "newer"}.intersection(initial), (
            mode,
            initial,
        )
        with patch.object(
            memory, "suppressed_sources", return_value={("control", "hidden")}
        ):
            filtered = turns()
            assert "allowed" in filtered and not {
                "hidden",
                "project",
                "current",
                "redacted",
                "newer",
            }.intersection(filtered)
        print(mode, "suppression verified, indirect seed retained", "seed0" in got)
        checks.append(
            dict(mode=mode, filtered=True, indirect_seed_alone="seed0" in got)
        )
    report = dict(
        controls=checks,
        encoder=local_encoder().revision,
        reranker=local_reranker().revision,
        rows=rows,
        complete=sum(r["full"] for r in rows),
        topPair=sum(r["topPair"] for r in rows),
    )
    from open_llm_vtuber import character_memory_sql_index as sql
    from open_llm_vtuber.agent.agents.basic_memory_agent import BasicMemoryAgent

    role, shared, project = memory.memory_namespaces("scope-smoke", "observatory")

    def add_facts(ns, level, owner, tag, code, amount):
        store = memory._load_store(ns)
        for key, value in (
            ("key", "觀星報名的代號是 " + code + "。"),
            ("amount", code + " 合計 " + str(amount) + " 元。"),
        ):
            store["entries"].append(
                dict(
                    id=tag + key,
                    scope_level=level,
                    scope_id=owner,
                    content=value,
                    source="manual",
                    status="active",
                    enabled=True,
                    created_at="2026-01-01T00:00:00+08:00",
                )
            )
        memory._save_store(ns, store)

    cases = [
        (role, "character", role, "role", "XY-321", 1130),
        (shared, "global_user", "local-user", "personal", "AP-420", 2240),
        (project, "project", "observatory", "project", "OR-511", 3350),
    ]
    for item in cases:
        add_facts(*item)
    add_facts(role, "project", "elsewhere", "mismatch", "XX-723", 4460)
    lookup = SimpleNamespace(actor=role, project="observatory", history="h")
    checks = []
    for path in ("hybrid", "canonical"):
        force = patch.object(
            memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError("test fallback")
        )
        with (
            force if path == "canonical" else nullcontext(),
            patch.object(sql, "vector_hits", wraps=sql.vector_hits) as vector,
        ):
            for _, scope, _, mode, code, amount in cases:
                ask = BasicMemoryAgent._format_relevant_memory_prompt(
                    SimpleNamespace(project_memory=mode),
                    "觀星報名多少錢？",
                    lookup=lookup,
                )
                present = [tag for *_, tag, c, a in cases if c in ask or str(a) in ask]
                print(path, mode, present, code in ask, str(amount) in ask)
                assert present == [mode] and code in ask and str(amount) in ask
                assert "XX-723" not in ask and "4460" not in ask
                checks.append([path, mode])
            if path == "hybrid":
                assert vector.call_count >= 3
    report["scope_controls"] = checks
    assert report["complete"] == report["topPair"] == len(seeds)

    (RUN / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
