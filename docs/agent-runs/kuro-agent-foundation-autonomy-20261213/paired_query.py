"""Interleave old/new episode text in one process with the same ranker and synthetic records."""
import argparse
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import random
from statistics import median
import tempfile
import time

from episode_cost import measure, percentile
from memory_bench import LLM, WORK


@contextmanager
def switch(path, historical):
    from historical_projection import projection
    old = os.getcwd()
    try:
        os.chdir(path)
        os.environ["KURO_MEMORY_ROOT"] = str(path / "memory")
        with projection() if historical else nullcontext():
            yield
    finally:
        os.chdir(old)


def run(base, n):
    from open_llm_vtuber.conversation_history_index import _CONVERSATION_HISTORY_INDEX as index
    from open_llm_vtuber.memory_rerank import local_reranker
    from open_llm_vtuber.memory_semantics import local_encoder
    arms = ["historic", "v4"]
    data = dict(size=n, arms={}, readings=[])
    for arm in arms:
        (base/arm).mkdir()
        with switch(base/arm, arm == "historic"):
            row = measure(n)
            assert row["found"] == 20
            data["arms"][arm] = row
            print("Prepared", arm, n, flush=True)
    data["encoder"] = local_encoder().revision
    data["ranker"] = local_reranker().revision
    pairs = random.Random(42).sample(range(n//2), 100)
    for i, pair in enumerate(pairs):
        key = f"ktt{pair:08}"
        sample = dict(pair=pair)
        for arm in arms[::1 if i%2 == 0 else -1]:
            with switch(base/arm, arm == "historic"):
                assert index.db_path().resolve().is_relative_to(base/arm)
                stamp = time.perf_counter()
                hits = index.search("cost", key+" 單據收在哪", project_id="fixture", max_snippets=4, token_budget=520)
                sample[arm] = round((time.perf_counter() - stamp)*1000, 3)
                sample[arm+"_hit"] = any(key in h.content for h in hits)
        data["readings"].append(sample)
    summary = {}
    for arm in arms:
        samples = [s[arm] for s in data["readings"]]
        summary[arm] = dict(p50_ms=round(median(samples), 2), p95_ms=percentile(samples),
                            found=sum(s[arm+"_hit"] for s in data["readings"]))
    differences = [s["v4"] - s["historic"] for s in data["readings"]]
    summary["v4_minus_historic"] = dict(p50_ms=round(median(differences), 2), faster=sum(d < 0 for d in differences))
    data["summary"] = summary
    print(json.dumps(summary))
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--size", type=int, default=10000)
    args = parser.parse_args()
    if not args.label.isalnum() or args.size < 200 or args.size % 2:
        parser.error("Use an alphanumeric label and even size >= 200")
    os.environ.update(KURO_MEMORY_ENCODER_DIR=str(LLM/"cache/companion-e8f8c211"),
                      KURO_MEMORY_ENCODER_THREADS="1",
                      KURO_MEMORY_RERANKER_DIR=str(LLM/"cache/recall-1427fd65"))
    from loguru import logger
    logger.remove()
    with tempfile.TemporaryDirectory(dir=WORK) as directory:
        result = run(Path(directory), args.size)
        (WORK / f"paired-{args.label}.json").write_text(json.dumps(result), encoding="utf8")
