"""Read-only calibration of rank fusion, using only the public development split."""
from dataclasses import replace
import json
import os
from collections import defaultdict
from pathlib import Path

from memory_bench import LLM, WORK, main


def trace():
    from open_llm_vtuber.conversation_history_index import ConversationHistoryIndex
    from open_llm_vtuber.memory_rerank import local_reranker
    from open_llm_vtuber.character_memory_retriever import estimate_tokens

    os.environ["KURO_MEMORY_RERANKER_DIR"] = str(LLM / "cache/recall-1427fd65")
    scorer = local_reranker()
    if scorer is None:
        raise RuntimeError("Relevance profile unavailable")
    os.environ.pop("KURO_MEMORY_RERANKER_DIR")
    samples = json.loads((WORK / "locomo10.json").read_bytes())[:3]
    original = ConversationHistoryIndex._pack_hits
    retrieval = ConversationHistoryIndex._query_scores

    def fused(self, *args, **kwargs):
        return retrieval(self, *args, **dict(kwargs, rerank=True))

    observations = defaultdict(list)
    prompts = {
        (s["sample_id"], " ".join(q["question"].split()).strip(" \t\r\n\"'`")): i
        for s in samples for i, q in enumerate(s["qa"])
    }
    ids = {
        (s["sample_id"], key, i): utterance["dia_id"]
        for s in samples for key, turns in s["conversation"].items()
        if key.startswith("session_") and isinstance(turns, list)
        for i, utterance in enumerate(turns)
    }

    def collect(self, hits, *, max_snippets, token_budget, query_text):
        candidates = original(self, hits, max_snippets=32, token_budget=100000, query_text=query_text)
        if not candidates:
            return []
        key = (candidates[0].conf_uid, query_text)
        key_id = f"{key[0]}/{prompts[key]}"
        scores = scorer.score(query_text, [hit.content for hit in candidates])
        for hit, score in zip(candidates, scores):
            span = hit.source_span or [hit.message_index]
            observations[key_id].append(dict(
                base=hit.score, logit=score, role=hit.role,
                found=[ids[hit.conf_uid, hit.history_uid, i] for i in range(span[0], span[-1]+1)],
                cost=estimate_tokens(hit.content) + 16,
            ))
        ordered = sorted(
            (replace(hit, score=score) for hit, score in zip(candidates, scores)),
            key=lambda h: h.score, reverse=True,
        )
        return original(self, ordered, max_snippets=max_snippets, token_budget=token_budget, query_text=query_text)

    ConversationHistoryIndex._query_scores = fused
    ConversationHistoryIndex._pack_hits = collect
    main()
    Path(WORK / "fusion-candidates.json").write_text(json.dumps(observations), encoding="utf-8")


if __name__ == "__main__":
    import sys
    sys.argv = [__file__, "dev-fusion", "--split", "dev"]
    from historical_projection import projection
    with projection():
        trace()
