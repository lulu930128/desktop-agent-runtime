"""Optional local relevance scoring over already authorized history excerpts."""
from __future__ import annotations

import hashlib
import os
import re
from time import perf_counter
from dataclasses import replace

from .memory_profile import LocalProfile
from .memory_semantics import recall_count

# cross-encoder/mmarco-mMiniLMv2-L12-H384-v1, 1427fd65 (Apache 2.0).
# The host loads the reviewed ONNX data only. No remote code or downloads.
DIGESTS = (
    "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
    "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
)


class LocalRelevance:
    def __init__(self, model, tokenizer):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model, tokenizer = model.read_bytes(), tokenizer.read_bytes()
        if (hashlib.sha256(model).hexdigest(), hashlib.sha256(tokenizer).hexdigest()) != DIGESTS:
            raise ValueError("Unverified relevance profile")
        self.tokenizer = Tokenizer.from_str(tokenizer.decode("utf-8"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(os.environ.get("KURO_MEMORY_RERANKER_THREADS", "4"))
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            model, sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.revision = DIGESTS[0]

    def score(self, question, passages):
        import numpy as np

        # Group by length to keep padding (and competing desktop CPU load) low.
        order = sorted(range(len(passages)), key=lambda i: len(passages[i]))
        logits = [0.0] * len(passages)
        for start in range(0, len(order), 4):
            batch = order[start : start + 4]
            enc = self.tokenizer.encode_batch([(question, passages[i]) for i in batch])
            feeds = {
                "input_ids": np.asarray([t.ids for t in enc], dtype=np.int64),
                "attention_mask": np.asarray([t.attention_mask for t in enc], dtype=np.int64),
            }
            predictions = self.session.run(["logits"], feeds)[0]
            if predictions.shape != (len(batch), 1) or not np.isfinite(predictions).all():
                raise ValueError("Unexpected relevance output")
            for i, row in zip(batch, predictions):
                logits[i] = float(row[0])
        return logits


local_reranker = LocalProfile("RERANKER", LocalRelevance)


def fuse(scores, dense):
    """Combine separate lists without adding cosine to unbounded BM25 scores."""
    if not dense:
        return scores
    merged = {}
    for votes, weight in ((scores, 1.0), (dense, 0.83)):
        for rank, identity in enumerate(sorted(votes, key=votes.get, reverse=True)):
            merged[identity] = merged.get(identity, 0.0) + weight / (12 + rank)
    return merged


def ranked_excerpts(ranker, query, candidates):
    """Keep the best contextual matches, with a prior from first-stage retrieval."""
    import math

    if not candidates:
        return []
    start = perf_counter()
    logits = ranker.score(query, [hit.content for hit in candidates])
    recall_count("rerank_items", len(candidates))
    recall_count("rerank_ms", round((perf_counter() - start) * 1000, 3))
    # Use relative evidence, not a threshold that presumes calibrated logits
    # across languages. No model is allowed to invent a snippet or its scope.
    # When multiple events are similarly relevant, a rank prior can hide
    # the evidence needed for a second hop. Otherwise give a bounded boost
    # to a conversation region supported by other eligible nearby turns.
    best = max(logits)
    competitive = sum(value > best - 2 for value in logits) >= 4
    weighted = []
    for i, (hit, value) in enumerate(zip(candidates, logits)):
        if competitive:
            weighted.append(value)
            continue
        neighbours = set()
        for other, score in zip(candidates, logits):
            if (other is not hit and _same_context(hit, other)
                    and abs(other.message_index - hit.message_index) <= 12
                    and score >= best - 6 and (not hit.turn_id or other.turn_id != hit.turn_id)):
                neighbours.add(other.turn_id or other.message_index)
                if len(neighbours) == 3:
                    break
        weighted.append(value - 0.5 * math.log1p(i) + math.log1p(len(neighbours)))
    strongest = max(weighted)
    result = [
        replace(hit, score=math.exp(value - strongest))
        for hit, value in zip(candidates, weighted)
        if value >= strongest - 6
    ]
    return sorted(result, key=lambda hit: hit.score, reverse=True)


def _same_context(a, b):
    return (a.conf_uid, a.history_uid, a.project_id) == (b.conf_uid, b.history_uid, b.project_id)


def with_reply(ranked, candidates, originals, limit):
    """Keep a highly ranked question with its immediately following self-report.

    Only use a turn already in the authorized candidate pool. Never invent a
    speaker by splitting a flattened excerpt or treating a model claim as a reply.
    """
    if not ranked or limit < 2:
        return ranked
    question = ranked[0]
    if (question.role != "episode" or not question.turn_id or not question.source_span
            or not re.search(r'[?？][\s”\]）)"」』]*$', question.content)):
        return ranked
    start = question.source_span[-1] + 1
    for item in candidates:
        if (not item.turn_id or item.turn_id == question.turn_id or not _same_context(item, question)
                or (item.source_span[0] if item.source_span else item.message_index) != start):
            continue
        def same_turn(hit):
            return _same_context(item, hit) and item.turn_id == hit.turn_id
        if any(same_turn(hit) for hit in ranked[:limit]):
            return ranked
        if item.role == "episode":
            # A four-message continuation has a different turn ID for the
            # first pair. Do not attribute that pair to the last speaker.
            if item.source_span != (start, start + 1):
                continue
            source = next((hit for hit in originals if same_turn(hit) and hit.role == "episode"
                           and hit.source_span == item.source_span), None)
            lines = source.content.splitlines() if source else []
            if len(lines) != 2 or not lines[0].startswith("user: ") or not lines[1].startswith("assistant claim: "):
                continue
            item = replace(item, content=lines[0][6:], role="user", message_index=start, source_span=())
        elif item.role not in ("user", "human"):
            continue
        return [question, replace(item, score=ranked[1].score if len(ranked) > 1 else question.score),
                *(hit for hit in ranked[1:] if not same_turn(hit))]
    return ranked
