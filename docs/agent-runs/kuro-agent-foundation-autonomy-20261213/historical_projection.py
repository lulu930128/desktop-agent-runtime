"""Ablations for the public LoCoMo development split only.

Reconstruct the old extractive projection and the rejected split-speaker
trial. No runtime imports these helpers. Always use memory_bench's scratch DB.
"""
from contextlib import contextmanager
import re
from unittest.mock import patch

from open_llm_vtuber.memory_semantics import local_encoder


def _summary(rows, *, legacy=False):
    from open_llm_vtuber.memory_episode import episode_messages
    for i, entry in episode_messages(rows, legacy=legacy):
        if entry["source_span"] != [i - 1, i]:
            raise ValueError("The historical ablation is only for individual public QA pairs")
        human, message = rows[i - 1], rows[i]
        fragments = []
        for role, source in (("user", human), ("assistant claim", message)):
            sentences = [
                s.strip()
                for s in re.split(r"(?<=[。！？.!?])\s*|\n+", source.get("content", ""))
                if s.strip()
            ]
            if not sentences:
                continue
            # Preserve constraints, numbers and open decisions even when context is compacted.
            salient = {0, len(sentences) - 1}
            salient.update(
                i
                for i, s in enumerate(sentences)
                if re.search(
                    r"\d|沒有|尚未|不|未|ない|ません|\b(not|never|pending|blocked|failed|decided)\b",
                    s,
                    re.I,
                )
            )
            encoder = local_encoder()
            if encoder and len(sentences) > 2:
                matrix = encoder.encode(sentences)
                salient.add(int((matrix @ matrix.mean(axis=0)).argmax()))
            fragments.append(
                role + ": " + " ".join(sentences[i] for i in sorted(salient))
            )
        yield i, dict(entry, content="\n".join(fragments))


@contextmanager
def projection(*, raw=False):
    from open_llm_vtuber import conversation_history_index as index
    build = index.episode_messages if raw else _summary
    with (patch.object(index, "episode_messages", build),
          patch.object(index, "excerpt_episode", lambda text, *_: text)):
        yield


def _scoring_units(hit, source):
    """Only split an intact two-message episode from our own projection.

    The episode writer flattens all user-supplied line breaks *before* adding
    its own separator. Ranking never changes the text or evidence we return.
    Keep long excerpts and cross-turn continuations together, and do not score
    any text that the reader did not receive.
    """
    if hit.role == "episode" and len(hit.source_span) == 2 and hit.source_span[1] == hit.source_span[0] + 1:
        parts = source.split("\n")
        if (len(parts) == 2 and parts[0].startswith("user: ") and parts[1].startswith("assistant claim: ")
                and " ".join(source.split()) == hit.content):
            return (parts[0][len("user: "):], parts[1][len("assistant claim: "):])
    return (hit.content,)


def ranked_excerpts(ranker, query, candidates, *, sources=None):
    """Keep the best contextual matches, with a prior from first-stage retrieval."""
    import math
    from dataclasses import replace

    if not candidates:
        return []
    # A strong match from one speaker can be diluted by the other speaker's
    # unrelated question or reaction. Batch the eligible units together.
    sources = sources or {}
    groups = [_scoring_units(hit, sources.get((hit.history_uid, hit.message_index), ""))
              for hit in candidates]
    values = iter(ranker.score(query, [text for group in groups for text in group]))
    logits = [max(next(values) for _ in group) for group in groups]
    # Use relative evidence, not a threshold that presumes calibrated logits
    # across languages. No model is allowed to invent a snippet or its scope.
    weighted = [logit - math.log1p(i) for i, logit in enumerate(logits)]
    strongest = max(weighted)
    result = [
        replace(hit, score=math.exp(value - strongest))
        for hit, value in zip(candidates, weighted)
        if value >= strongest - 5
    ]
    return sorted(result, key=lambda hit: hit.score, reverse=True)
