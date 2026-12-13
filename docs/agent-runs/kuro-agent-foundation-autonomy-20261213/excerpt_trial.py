"""Development-only matched ablation. Never reads a desktop history or gold label.

Reconstruct only contiguous, complete pairs on the same public data that
memory_bench writes. Compare the candidate order from the original index vs.
indexing the same verbatim excerpts. See evidence_observation for diagnostics.
"""
import argparse
from dataclasses import replace
import json
import sys
from unittest.mock import patch

from memory_bench import WORK, main


def experiment():
    from open_llm_vtuber import conversation_history_index as index
    from open_llm_vtuber.character_memory_retriever import clean_text, keyword_terms
    cli = argparse.ArgumentParser()
    cli.add_argument("--index", action="store_true")
    cli.add_argument("--pair", action="store_true")
    args = cli.parse_args()
    samples = json.loads((WORK / "locomo10.json").read_bytes())[:3]
    entries = {(s["sample_id"], k, i): r["speaker"] + ": " + r["text"]
               for s in samples for k, rows in s["conversation"].items()
               if isinstance(rows, list) and k.startswith("session_")
               for i, r in enumerate(rows)}
    from historical_projection import ranked_excerpts as original, projection

    def label(first, second):
        return "user: " + " ".join(first.split()) + "\nassistant claim: " + " ".join(second.split())

    def capture(model, query, candidates, *, sources):
        data, view = {}, []
        terms = sorted(keyword_terms(query), key=lambda t: (-len(t), t))

        def excerpt(text, limit):
            if len(text) <= limit:
                return text
            match = next((i for word in terms if (i := text.lower().find(word)) >= 0), 0)
            offset = max(0, min(match - limit // 3, len(text) - limit + 2))
            prefix = "… " if offset else ""
            end = offset + limit - len(prefix)
            suffix = "…" if end < len(text) else ""
            return prefix + text[offset:end - len(suffix)].strip() + suffix

        for hit in candidates:
            i = hit.message_index
            if hit.role == "episode" and hit.source_span == (i-1, i):
                pair = [entries[hit.conf_uid, hit.history_uid, j] for j in (i-1,i)]
                room = 360 - len(label("", ""))
                budgets = [max(room//2, room-len(pair[1-j])) for j in range(2)]
                text = label(*(excerpt(v, n) for v,n in zip(pair,budgets)))
                assert len(text) <= 360
                data[hit.history_uid, i] = text
                hit = replace(hit, content=clean_text(text, max_len=360))
            view.append(hit)
        return original(model, query, view, sources={} if args.pair else data)

    arm = "updated" if args.index else "same"
    kind = "pair" if args.pair else "unit"
    sys.argv = [__file__, f"raw-{arm}-{kind}", "--split", "dev", "--rerank"]
    with projection(raw=args.index), patch.object(index, "ranked_excerpts", capture):
        main()


if __name__ == "__main__":
    experiment()
