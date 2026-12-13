"""Time real local extraction and canonical + derived writes on synthetic stores."""
import collections
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
LLM = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(LLM / "src"), str(LLM), str(ROOT)]


def run(count, clauses):
    from open_llm_vtuber import character_memory_manager as manager

    actor = f"test-{count}-{clauses}"
    repository = manager._MEMORY_REPOSITORY
    store = repository.empty_store(actor)
    # Seed authorized synthetic rows independently of the measured turn.
    for number in range(count):
        tmp = repository.empty_store(actor)
        manager._upsert_memory(
            tmp, content=f"舊物品編號 A{number} 放在書桌。", memory_type="fact",
            source="manual", history_uid="seed", scope_id=actor, importance=0.7,
            confidence=0.9, evidence=dict(character_id=actor, turn_id=f"seed-{number}"),
        )
        store["entries"].extend(tmp["entries"])
    manager._save_store(actor, store)
    manager.suppressed_sources(actor)
    times = []
    totals = collections.Counter()
    load, save = repository.load, repository.save

    def on_load(conf_uid):
        totals["loads"] += 1
        return load(conf_uid)

    def on_save(conf_uid, snapshot):
        save(conf_uid, snapshot)
        totals["saves"] += 1
        totals["bytes"] += repository.store_path(conf_uid).stat().st_size

    repeats = 7
    with patch.object(repository, "load", on_load), patch.object(repository, "save", on_save):
        for ordinal in range(repeats):
            prompt = "請記住" + "，".join(
                f"書展的作品編號 T{ordinal}-{number} 放在櫃子" for number in range(clauses)
            )
            start = time.perf_counter()
            changed, notes = manager.process_character_memory_turn(
                conf_uid=actor, history_uid="synthetic", user_text=prompt, turn_id=f"turn-{ordinal}"
            )
            times.append(round(1000 * (time.perf_counter() - start), 2))
            if not changed or len(notes) != clauses:
                raise AssertionError(notes)
    rows = load(actor)["entries"]
    assert len(rows) == count + clauses * repeats, len(rows)
    assert len({r["id"] for r in rows}) == len(rows)
    return dict(
        base=count, clauses=clauses, repeats=repeats, final=len(rows),
        p50_ms=statistics.median(times), max_ms=max(times), times_ms=times, **totals,
    )


if __name__ == "__main__":
    original = Path.cwd()
    with tempfile.TemporaryDirectory() as work:
        try:
            os.chdir(work)
            os.environ.update(KURO_MEMORY_ROOT=str(Path(work) / "memory"), KURO_MEMORY_ENCODER_DIR="")
            os.environ.pop("KURO_PERSONAL_EXPERIENCE_CONFIG", None)
            for n in (0, 1000):
                for k in (1, 4, 12):
                    print(json.dumps(run(n, k)), flush=True)
        finally:
            os.chdir(original)
