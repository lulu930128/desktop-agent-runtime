"""Offline questions and utterances on the public development split only.

Use after candidate_replay.py. Weights, labels and output IDs stay under
.tmp. Only public text enters the local reranker. No answer keys or services.
"""
import argparse
import hashlib
import json
import os
import time

from memory_bench import WORK, PREVIOUS, LLM


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--neighbours", type=int, default=0)
    args = parser.parse_args()
    if args.neighbours < 0:
        parser.error("negative range")
    corpus = (WORK / "locomo10.json").read_bytes()
    expected = json.loads((PREVIOUS / "PublicFinal.json").read_bytes())["corpus_sha256"]
    assert hashlib.sha256(corpus).hexdigest() == expected
    samples = {s["sample_id"]: s for s in json.loads(corpus)[:3]}
    observations = json.loads((WORK / "fusion-candidates.json").read_bytes())
    source = {}
    for actor, sample in samples.items():
        source[actor] = {entry["dia_id"]: (name, i)
                         for name, turns in sample["conversation"].items() if isinstance(turns, list)
                         for i, entry in enumerate(turns)}
    os.environ["KURO_MEMORY_RERANKER_DIR"] = str(LLM / "cache/recall-1427fd65")
    from open_llm_vtuber.memory_rerank import local_reranker
    ranker = local_reranker()
    assert ranker
    scores = {}
    if args.neighbours:
        scores = json.loads((WORK / "scores-units0.json").read_bytes())
    start = time.monotonic()
    count = 0
    for key, rows in observations.items():
        actor, qid = key.split("/")
        question = samples[actor]["qa"][int(qid)]["question"]
        candidates = {}
        saved = scores.setdefault(key,{})
        for row in rows:
            for index in row["found"]:
                session, n = source[actor][index]
                turns = samples[actor]["conversation"][session]
                for item in turns[max(0,n-args.neighbours):n+args.neighbours+1]:
                    if item["dia_id"] not in saved:
                        candidates[item["dia_id"]] = item["speaker"] + ": " + item["text"]
        if candidates:
            current = ranker.score(question, list(candidates.values()))
            saved.update(zip(candidates, current))
            count += len(current)
        if len(scores) % 100 == 0 and not args.neighbours:
            print(len(scores), count, round(time.monotonic()-start, 3), flush=True)
    assert set(scores) == set(observations)
    target = WORK / f"scores-units{args.neighbours}.json"
    target.write_text(json.dumps(scores), encoding="utf-8")
    print(len(scores), count, round(time.monotonic()-start, 3))


if __name__ == "__main__":
    main()
