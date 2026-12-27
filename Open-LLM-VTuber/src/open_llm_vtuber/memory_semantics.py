"""Local multilingual encoder for the existing repository and its derived indexes.

Model assets are selected on the host. No network fallback or model code execution.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter

from .memory_profile import LocalProfile
from .character_memory_repository import memory_namespaces


class LocalEncoder:
    def __init__(self, model: Path, tokenizer: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        data, vocab = model.read_bytes(), tokenizer.read_bytes()
        digest = hashlib.sha256(b"masked-mean-v1")
        digest.update(data)
        digest.update(vocab)
        self.revision = digest.hexdigest()
        if (model.parent.name.casefold() == "companion-e8f8c211"
                and self.revision != "4643b697e080728286a2344df54c1b10447ddc693f0fd212542c9b37ee5efda3"):
            raise ValueError("Unverified companion profile")
        self.tokenizer = Tokenizer.from_str(vocab.decode("utf-8"))
        self.tokenizer.enable_truncation(
            max_length=128
        )  # MiniLM sentence-transformers profile
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>") or 0)
        options = ort.SessionOptions()
        options.intra_op_num_threads = int(
            os.environ.get("KURO_MEMORY_ENCODER_THREADS", "1")
        )
        self.session = ort.InferenceSession(
            data, sess_options=options, providers=["CPUExecutionProvider"]
        )

    def encode(self, texts):
        import numpy as np

        tokens = self.tokenizer.encode_batch(texts)
        inputs = {
            "input_ids": [t.ids for t in tokens],
            "attention_mask": [t.attention_mask for t in tokens],
            "token_type_ids": [t.type_ids for t in tokens],
        }
        feeds = {
            i.name: np.asarray(inputs[i.name], dtype=np.int64)
            for i in self.session.get_inputs()
        }
        hidden = self.session.run(None, feeds)[0]
        mask = feeds["attention_mask"][:, :, None]
        pooled = (hidden * mask).sum(axis=1) / mask.sum(axis=1).clip(min=1)
        return (
            pooled / np.linalg.norm(pooled, axis=1, keepdims=True).clip(min=1e-12)
        ).astype("<f4")


local_encoder = LocalProfile("ENCODER", LocalEncoder)


class _QueryVectors:
    """One worker per lookup. No entries, permissions or SQL results are cached."""

    def __init__(self):
        self.encoder = None
        self.profile = None
        self.vectors = {}

    def vector(self, encoder, query, stats):
        # LocalEncoder.revision covers the model, tokenizer bytes and pooling.
        # Compare the live tokenizer/truncation too. Retire the whole generation
        # on a profile switch, even if a previous model is later restored.
        tokenizer = getattr(encoder, "tokenizer", None)
        profile = (encoder.revision, id(tokenizer), getattr(tokenizer, "truncation", None))
        if self.encoder is not encoder or self.profile != profile:
            self.encoder, self.profile = encoder, profile
            self.vectors.clear()
        if query not in self.vectors:
            start = perf_counter()
            stats["encodes"] += 1
            self.vectors[query] = encoder.encode([query])[0]
            stats["encode_ms"] += round(1000 * (perf_counter() - start), 3)
        return self.vectors[query]


@dataclass
class _Recall:
    lookup: object
    owners: tuple
    stats: Counter = field(default_factory=Counter)
    cache: _QueryVectors | None = field(default_factory=_QueryVectors)


_recall = ContextVar("memory_recall", default=None)


@contextmanager
def recall_scope(lookup):
    """Bind to the captured turn, including to_thread and direct prompt calls."""
    current = _recall.get()
    if current is not None and current.lookup is lookup:
        yield current.stats
        return
    state = _Recall(lookup, tuple(memory_namespaces(lookup.actor, getattr(lookup, "project", ""))))
    token = _recall.set(state)
    try:
        yield state.stats
    finally:
        # Cancelling to_thread leaves a copy of this context in the worker.
        # Detach instead of mutating an in-flight dictionary during inference.
        state.cache = None
        state.lookup = None
        _recall.reset(token)


def recall_count(key, amount=1):
    state = _recall.get()
    if state is not None:
        state.stats[key] += amount


def vector_schema(conn):
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS semantic_vectors(
            owner TEXT, id TEXT, revision TEXT, vector BLOB,
            PRIMARY KEY(owner,id));
        CREATE TABLE IF NOT EXISTS semantic_terms(
            owner TEXT, term INTEGER, id TEXT, PRIMARY KEY(owner,term,id));
        CREATE INDEX IF NOT EXISTS semantic_terms_id ON semantic_terms(owner,id);
    """)


def _terms(vector):
    import numpy as np

    # Signed largest coordinates form an inverted candidate index. Exact cosine reranks candidates.
    axes = np.argsort(-np.abs(vector), kind="stable")[:24]
    return [int(axis + 1) * (1 if vector[axis] >= 0 else -1) for axis in axes]


def remove_vector(conn, owner, identity):
    conn.execute("DELETE FROM semantic_terms WHERE owner=? AND id=?", (owner, identity))
    conn.execute(
        "DELETE FROM semantic_vectors WHERE owner=? AND id=?", (owner, identity)
    )


def put_vector(conn, owner, identity, encoder, vector):
    remove_vector(conn, owner, identity)
    conn.execute(
        "INSERT INTO semantic_vectors VALUES(?,?,?,?)",
        (owner, identity, encoder.revision, vector.tobytes()),
    )
    conn.executemany(
        "INSERT INTO semantic_terms VALUES(?,?,?)",
        ((owner, term, identity) for term in _terms(vector)),
    )


def vector_hits(
    conn, owner, encoder, query, threshold, limit, *, eligible_sql="", eligible_args=()
):
    import numpy as np

    state = _recall.get()
    recall_count("vector_queries")
    cache = state.cache if state and owner in state.owners else None
    vector = cache.vector(encoder, query, state.stats) if cache else encoder.encode([query])[0]
    terms = _terms(vector)
    placeholders = ",".join("?" for _ in terms)
    # Weight rare coordinates: repetitive day-to-day exchanges may share most
    # high-amplitude dimensions. Read only posting keys until scope and ranking
    # yield a candidate list; each float vector is fetched once per finalist.
    frequencies = conn.execute(
        f"SELECT term,count(*) FROM semantic_terms WHERE owner=? AND term IN ({placeholders}) GROUP BY term",
        (owner, *terms),
    )
    weighted = [(term, 1.0 / count**0.5) for term, count in frequencies]
    if not weighted:
        return {}
    values = ",".join("(?,?)" for _ in weighted)
    rows = conn.execute(
        f"""
        WITH weights(term,weight) AS (VALUES {values}),
        overlap AS MATERIALIZED (
            SELECT s.id,sum(w.weight) AS strength FROM weights w
            CROSS JOIN semantic_terms s ON s.owner=? AND s.term=w.term GROUP BY s.id
        ), eligible AS MATERIALIZED (
            SELECT s.id FROM overlap s WHERE 1=1 {eligible_sql}
            ORDER BY s.strength DESC,s.id LIMIT ?
        )
        SELECT v.id,v.vector FROM eligible e CROSS JOIN semantic_vectors v
          ON v.owner=? AND v.id=e.id AND v.revision=?
        """,
        (
            *[value for pair in weighted for value in pair],
            owner,
            *eligible_args,
            limit,
            owner,
            encoder.revision,
        ),
    )
    scores = [
        (identity, float(np.frombuffer(blob, dtype="<f4") @ vector))
        for identity, blob in rows
    ]
    recall_count("cosine_candidates", len(scores))
    return {identity: score for identity, score in scores if score >= threshold}
