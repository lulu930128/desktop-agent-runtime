"""Optional local relevance scoring over already authorized history excerpts."""
from __future__ import annotations

import hashlib
import os

from .memory_profile import LocalProfile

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
    from dataclasses import replace

    if not candidates:
        return []
    logits = ranker.score(query, [hit.content for hit in candidates])
    # Use relative evidence, not a threshold that presumes calibrated logits
    # across languages. No model is allowed to invent a snippet or its scope.
    # Keep a modest rank prior. The first-stage vector and lexical scores
    # have already selected the candidates; counting their full influence
    # again discarded useful second sources in multi-evidence queries.
    weighted = [logit - 0.5 * math.log1p(i) for i, logit in enumerate(logits)]
    strongest = max(weighted)
    result = [
        replace(hit, score=math.exp(value - strongest))
        for hit, value in zip(candidates, weighted)
        if value >= strongest - 6
    ]
    return sorted(result, key=lambda hit: hit.score, reverse=True)
