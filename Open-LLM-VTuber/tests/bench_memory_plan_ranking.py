"""Use ProjectTestTemp and the VT test path. Run --before and current separately."""
from contextlib import nullcontext
from math import ceil
from pathlib import Path
import os
import subprocess
import sys
from time import perf_counter
from unittest.mock import patch


def baseline():
    # Only these three modules changed for P10. All three were clean at P0.
    import open_llm_vtuber
    scratch = Path(os.environ["PROJECT_TEST_TEMP"]) / "before-p10"
    scratch.mkdir(exist_ok=True)
    for name in ("character_memory_manager", "character_memory_sql_index", "character_memory_retriever"):
        data = subprocess.check_output([
            "git", "show", f"770ce94ff2fc613170f8b1e4b7c8b330784f5f10:Open-LLM-VTuber/src/open_llm_vtuber/{name}.py",
        ], cwd=Path(__file__).resolve().parents[1])
        (scratch / (name+".py")).write_bytes(data)
    open_llm_vtuber.__path__.insert(0, str(scratch))


def fusion(pack, plan):
    # The fixture has no linked facts. Fuse the baseline rank and plan rank
    # at the original packing boundary, before either budget is applied.
    def rerank(rows, **kwargs):
        def priority(row):
            return tuple((priorities + [item]).index(item) for priorities, item in (
                (plan.scope_priority, row["scope_level"]), (plan.memory_types, row["memory_type"])))
        category = {id(row): n for n, row in enumerate(sorted(rows, key=priority), 1)}
        combined = [(1/(60+n) + 1/(60+category[id(row)]), row) for n, row in enumerate(rows, 1)]
        return pack([row for _, row in sorted(combined, key=lambda p: -p[0])], **kwargs)
    return rerank


def compare(before):
    if before:
        baseline()
    from test_memory_plan_ranking import LABELS, PlanRanking, Synonyms, index, memory
    fixture = PlanRanking()
    fixture.setUp()
    try:
        owner = memory._MEMORY_RETRIEVER
        for route in ("sql", "canonical", "semantic"):
            inputs = LABELS
            if route == "canonical":
                source = patch.object(memory._MEMORY_INDEX, "lookup", side_effect=RuntimeError)
            elif route == "semantic":
                source = patch.object(index, "local_encoder", return_value=Synonyms())
                inputs = (("coastal navigation beacon", "reef", "light"),)
            else:
                source = nullcontext()
            with source, patch.object(memory.logger, "warning"):
                for mode in (("before", "rrf") if before else ("category",)):
                    times = []
                    top = recall = violations = 0
                    for query, project, expected in inputs:
                        plan = memory.infer_memory_read_plan(query, max_entries=5)
                        sample = (patch.object(owner, "_pack_entries", fusion(owner._pack_entries, plan))
                                  if mode == "rrf" else nullcontext())
                        with sample:
                            for i in range(6):
                                started = perf_counter()
                                result = memory.list_character_memories(fixture.actor, project_id=project,
                                                                        read_plan=plan, max_entries=5)
                                if i:
                                    times.append(1000*(perf_counter()-started))
                        ids = [row["id"] for row in result]
                        top += ids[:1] == [expected]
                        recall += expected in ids
                        violations += sum(row["id"] in {"denied", "disabled", "expired", "unknown"} or
                                          (row["scope_level"] == "project" and row["scope_id"] != project) or
                                          (row["id"] == "former" and not plan.cutoff) or
                                          (row["id"] == "current" and bool(plan.cutoff)) for row in result)
                    print(route, mode, "n", len(inputs), "top1", top, "recall5", recall,
                          "wrong", len(inputs)-top, "ineligible", violations,
                          "p95_ms", round(sorted(times)[ceil(.95*len(times))-1], 3))
    finally:
        fixture.doCleanups()


if __name__ == "__main__":
    if not os.environ.get("PROJECT_TEST_TEMP"):
        raise RuntimeError("Use ProjectTestTemp")
    compare("--before" in sys.argv)
