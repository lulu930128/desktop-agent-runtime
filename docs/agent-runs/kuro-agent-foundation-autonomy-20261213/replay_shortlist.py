"""Calibrate history candidate depth and score gap using the public dev split."""
import argparse
import json
import sys
from unittest.mock import patch

from memory_bench import WORK, main


def run():
    from open_llm_vtuber import conversation_history_index as index
    from open_llm_vtuber.character_memory_retriever import clean_text, estimate_tokens

    cli = argparse.ArgumentParser()
    cli.add_argument("depth", type=int)
    args = cli.parse_args()
    assert args.depth > 0
    samples = json.loads((WORK / "locomo10.json").read_bytes())[:3]
    prompts = {(s["sample_id"], clean_text(q["question"], max_len=600)): i
               for s in samples for i, q in enumerate(s["qa"])}
    source = {(s["sample_id"], name, i): m["dia_id"]
              for s in samples for name, rows in s["conversation"].items()
              if name.startswith("session_") and isinstance(rows, list)
              for i, m in enumerate(rows)}
    shortlist = {}
    original = index.ranked_excerpts
    pack = index.ConversationHistoryIndex._pack_hits

    def deeper(self, hits, *, max_snippets, token_budget, query_text):
        if max_snippets > 4:
            max_snippets = args.depth
            token_budget = args.depth * 136
        return pack(self, hits, max_snippets=max_snippets, token_budget=token_budget, query_text=query_text)

    def capture(model, query, candidates):
        if not candidates:
            return []
        actor = candidates[0].conf_uid
        key = f"{actor}/{prompts[actor,query]}"
        scores = model.score(query, [h.content for h in candidates])
        rows = []
        for hit, logit in zip(candidates, scores):
            span = hit.source_span or (hit.message_index,)
            rows.append(dict(found=[source[actor, hit.history_uid, j] for j in range(span[0], span[-1]+1)],
                             role=hit.role, cost=estimate_tokens(hit.content)+16, logit=logit, base=hit.score))
        shortlist[key] = rows
        with patch.object(model, "score", return_value=scores):
            return original(model, query, candidates)

    sys.argv = [__file__, f"pool-{args.depth}", "--split", "dev", "--rerank"]
    with patch.object(index.ConversationHistoryIndex, "_pack_hits", deeper), patch.object(index, "ranked_excerpts", capture):
        main()
    (WORK / f"pool-{args.depth}.json").write_text(json.dumps(shortlist), encoding="utf8")


if __name__ == "__main__":
    run()
