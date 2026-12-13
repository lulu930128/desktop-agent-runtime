"""Attribute changed LoCoMo source coverage to a stage. No dialogue leaves the sandbox."""
from collections import Counter
import json
import os
import sys
from unittest.mock import patch

from memory_bench import WORK, main


def trace(old, new):
    import memory_bench
    from open_llm_vtuber import conversation_history_index as index

    baseline, candidate = [json.loads((WORK / f"bench-{label}.json").read_bytes()) for label in (old, new)]
    assert baseline["corpus_sha256"] == candidate["corpus_sha256"]
    targets = {}
    for a, b in zip(baseline["rows"], candidate["rows"], strict=True):
        assert all(a.get(k) == b.get(k) for k in ("sample", "id", "category", "gold", "scored"))
        if a["scored"] and a["recall"] == 1 and b["recall"] < 1:
            targets.setdefault(b["sample"], []).append(b)
    evaluate = memory_bench.evaluate
    pack = index.ConversationHistoryIndex._pack_hits
    counts = {name: Counter() for name in ("all", "multi")}
    traces = []

    def capture(self, hits, **kwargs):
        packed = pack(self, hits, **kwargs)
        ids = lambda hit: set(
            sources[(hit.history_uid, i)]
            for i in (range(hit.source_span[0], hit.source_span[-1]+1) if hit.source_span else [hit.message_index])
        )
        if kwargs["max_snippets"] > 4:
            traces.append(dict(pool=[ids(h) for h in hits], shortlist=[ids(h) for h in packed]))
        else:
            if not traces or "published" in traces[-1]:
                traces.append(dict(pool=[], shortlist=[]))
            traces[-1].update(ranked=[ids(h) for h in hits], published=[ids(h) for h in packed])
        return packed

    sources = {}

    def select(samples):
        sample, = samples
        rows = targets.get(sample["sample_id"], [])
        if not rows:
            return []
        sources.clear()
        sources.update({(name, i): turn["dia_id"] for name, turns in sample["conversation"].items()
                        if name.startswith("session_") and isinstance(turns, list) for i, turn in enumerate(turns)})
        traces.clear()
        seen = evaluate([{**sample, "qa": [sample["qa"][q["id"]] for q in rows]}])
        for actual, record, steps in zip(seen, rows, traces, strict=True):
            for key in ["all"] + (["multi"] if record["category"] == 1 else []):
                tally = counts[key]
                tally["questions"] += 1
                if actual["found"] != record["found"]:
                    tally["replay_changed"] += 1
                    continue
                for missing in set(record["gold"]) - set(record["found"]):
                    for name, reason in (("pool", "outside_pool"), ("shortlist", "outside_shortlist"),
                                         ("ranked", "relative_gap"), ("published", "final_pack")):
                        if not any(missing in values for values in steps[name]):
                            if name == "published" and any(missing in values for values in steps["ranked"][:4]):
                                reason = "token_budget"
                            tally[reason] += 1
                            break
        return seen

    with (patch.object(index.ConversationHistoryIndex, "_pack_hits", capture),
          patch.object(memory_bench, "evaluate", select)):
        main()
    print(json.dumps(counts), flush=True)


if __name__ == "__main__":
    label1, label2 = sys.argv[1:]
    sys.argv = [__file__, f"loss-{label1}-{label2}", "--rerank"]
    trace(label1, label2)
