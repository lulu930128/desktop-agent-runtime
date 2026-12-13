"""Matched, synthetic measurements of indexing, appending and retrieval.

Run the same test with --historical and without it. No runtime profiles,
network access or owner records are read. Existing model files are required.
"""
import argparse
from contextlib import closing, nullcontext
import json
import os
from pathlib import Path
from statistics import median
import tempfile
import time

from memory_bench import WORK, LLM


def row(i):
    pair = i // 2
    topic = ["陶藝展", "山間書店", "舊圖書館", "天文台", "葡萄園"][pair%5]
    identifier = f"ktt{pair:08}"
    extra = ("註記採多段落。先聯絡志工。再與主辦方討論能否提供無障礙交通。"*20
             if pair % 20 == 0 else "")
    return dict(role="ai" if i%2 else "human", turn_id=f"t{pair}", project_id="fixture",
                timestamp="2026-01-01T03:04:05", completion="complete" if i%2 else "received",
                content=(f"上週到{topic}。我把單據 {identifier} 放在旅遊手帳裡。午休時下起雨來。"
                         if i%2 == 0 else f"我記下了。{extra}下次去{topic}時可以先查看手帳。"))


def percentile(sample):
    return round(sorted(sample)[int(len(sample)*.95)], 2)


def measure(n):
    from open_llm_vtuber import chat_history_manager as h
    from open_llm_vtuber.conversation_history_index import _CONVERSATION_HISTORY_INDEX as index
    from open_llm_vtuber.memory_rerank import local_reranker
    from open_llm_vtuber.memory_semantics import local_encoder

    actor = "cost"
    uid = h.create_new_history(actor)
    path = Path(h._get_safe_history_path(actor, uid))
    assert index.db_path().resolve().is_relative_to(Path.cwd()) and path.resolve().is_relative_to(Path.cwd())
    assert local_encoder() and local_reranker()
    data = json.loads(path.read_bytes())
    data.extend(row(i) for i in range(n))
    data[0]["message_count"] = n
    h._write_history(path, data)
    start = time.perf_counter()
    index.sync(actor)
    build = time.perf_counter() - start
    with closing(index._connect()) as conn:
        space = conn.execute("pragma page_size").fetchone()[0] * conn.execute("pragma page_count").fetchone()[0]
        rows = conn.execute("select count(*) from semantic_vectors").fetchone()[0]
        assert rows == n // 2
    appended = []
    for i in range(n,n+20):
        message = row(i)
        message.pop("timestamp")
        start = time.perf_counter()
        h.store_message(actor, uid, **message)
        appended.append((time.perf_counter() - start) * 1000)
    with closing(index._connect()) as conn:
        vectors = conn.execute("select count(*) from semantic_vectors").fetchone()[0]
        assert vectors == rows + 10
    reads, covered = [], 0
    for pair in [n//4 + offset for offset in range(10)] + list(range(n//2, n//2+10)):
        key = f"ktt{pair:08}"
        start = time.perf_counter()
        hits = index.search(actor, key+" 單據收在哪", project_id="fixture", max_snippets=4, token_budget=520)
        reads.append((time.perf_counter() - start)*1000)
        covered += int(any(key in hit.content for hit in hits))
    assert not index.search(actor, "陶藝展", project_id="other")
    return dict(n=n, build=round(build, 3), db=space, vectors=vectors, found=covered,
                append50=round(median(appended), 2), append95=percentile(appended),
                read50=round(median(reads), 2), read95=percentile(reads))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("label")
    parser.add_argument("--historical", action="store_true")
    parser.add_argument("--sizes", type=int, nargs="+", default=[100,1000,10000])
    options = parser.parse_args()
    if not options.label.isalnum() or not all(n >= 40 and n%2 == 0 for n in options.sizes):
        parser.error("Provide an alphanumeric label and even sizes >= 40")
    base = Path.cwd()
    os.environ.update(KURO_MEMORY_ENCODER_DIR=str(LLM/"cache/companion-e8f8c211"),
                      KURO_MEMORY_ENCODER_THREADS="1",
                      KURO_MEMORY_RERANKER_DIR=str(LLM/"cache/recall-1427fd65"))
    from loguru import logger
    logger.remove()
    from historical_projection import projection
    rows = []
    with projection() if options.historical else nullcontext():
        for size in options.sizes:
            with tempfile.TemporaryDirectory(dir=WORK) as sandbox:
                try:
                    os.chdir(sandbox)
                    os.environ["KURO_MEMORY_ROOT"] = str(Path(sandbox)/"memory")
                    result = dict(historical=options.historical, **measure(size))
                    rows.append(result)
                    print(json.dumps(result),flush=True)
                finally:
                    os.chdir(base)
    (WORK/f"cost-{options.label}.json").write_text(json.dumps(rows), encoding="utf8")


if __name__ == "__main__":
    main()
