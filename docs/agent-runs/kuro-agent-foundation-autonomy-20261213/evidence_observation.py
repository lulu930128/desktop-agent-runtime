"""Observe the production shortlist and reranker on the public development split.

Only comparison flags, source offsets, costs and logits are saved under .tmp.
No development aid is imported by a runtime process or uses a real profile.
"""
import json
import sys
from unittest.mock import patch

from memory_bench import WORK, main


def observe():
    from open_llm_vtuber import conversation_history_index as index
    from open_llm_vtuber.character_memory_retriever import estimate_tokens
    from historical_projection import _scoring_units, projection, ranked_excerpts as rank
    from open_llm_vtuber.character_memory_retriever import clean_text

    samples = json.loads((WORK / "locomo10.json").read_bytes())[:3]
    lookup = {(s["sample_id"], clean_text(q["question"], max_len=600)): i
              for s in samples for i, q in enumerate(s["qa"])}
    records = {(s["sample_id"], name, i): r
               for s in samples for name, sessions in s["conversation"].items()
               if name.startswith("session_") and isinstance(sessions, list)
               for i, r in enumerate(sessions)}
    saved = {}
    pack = index.ConversationHistoryIndex._pack_hits
    sources = {}

    def stash(self, hits, **kwargs):
        if kwargs["max_snippets"] > 4:
            sources.clear()
            sources.update({(h.history_uid, h.message_index): h.content for h in hits if h.role == "episode"})
        return pack(self, hits, **kwargs)

    def capture(model, query, candidates):
        if not candidates:
            return []
        actor = candidates[0].conf_uid
        identity = f"{actor}/{lookup[actor, query]}"
        original = model.score
        scores = []

        def record(q, units):
            scores.extend(original(q, units))
            return scores

        with patch.object(model, "score", record):
            result = rank(model, query, candidates, sources=sources)
        if identity not in saved:
            groups = []
            start = 0
            for hit in candidates:
                span = hit.source_span or (hit.message_index,)
                entries = [records[actor, hit.history_uid, i] for i in range(span[0], span[-1]+1)]
                raw = [e["speaker"] + ": " + e["text"] for e in entries]
                units = _scoring_units(hit, sources.get((hit.history_uid, hit.message_index), ""))
                end = start + len(units)
                groups.append(dict(
                    found=[e["dia_id"] for e in entries], role=hit.role,
                    score=scores[start:end], exact=list(units) == raw,
                    clipped=len(hit.content) >= 359, cost=estimate_tokens(hit.content)+16,
                ))
                start = end
            assert start == len(scores)
            saved[identity] = groups
        return result

    with (projection(), patch.object(index.ConversationHistoryIndex, "_pack_hits", stash),
          patch.object(index, "ranked_excerpts", capture)):
        main()
    target = WORK / "observed-shortlist.json"
    target.write_text(json.dumps(saved), encoding="utf8")


if __name__ == "__main__":
    sys.argv = [__file__, "observe-dev", "--split", "dev", "--rerank"]
    observe()
