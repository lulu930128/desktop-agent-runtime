"""Thread-safe lazy loading for the process's shared, local ONNX sessions."""
from __future__ import annotations

import os
from pathlib import Path
import threading

from loguru import logger


class LocalProfile:
    def __init__(self, name, factory):
        self.name = name
        self.env = f"KURO_MEMORY_{name}_DIR"
        self.factory = factory
        self.lock = threading.Lock()
        self._loaded = (None, None)
        self._status = {"state": "pending"}

    def status(self):
        # Reporting status must not initialize models, block on cold start, or
        # claim that a model was used merely because its assets are on disk.
        return dict(self._status) if os.getenv(self.env) else {"state": "off"}

    def __call__(self):
        path = os.getenv(self.env)
        if not path:
            return None
        root = Path(path)
        model, tokenizer = root / "model_quint8_avx2.onnx", root / "tokenizer.json"
        try:
            stamp = tuple(
                (info.st_ino, info.st_mtime_ns, info.st_size)
                for info in (model.stat(), tokenizer.stat())
            )
        except (OSError, ValueError) as exc:
            self._status = {"state": "unavailable", "error": type(exc).__name__}
            return None
        key = (root.absolute(), stamp, os.getenv(f"KURO_MEMORY_{self.name}_THREADS"))
        loaded, instance = self._loaded
        if loaded == key and self._status["state"] in {"loaded", "failed"}:
            return instance
        with self.lock:
            loaded, instance = self._loaded
            if loaded == key and self._status["state"] in {"loaded", "failed"}:
                return instance
            self._status = {"state": "loading"}
            try:
                instance = self.factory(model, tokenizer)
                state = {"state": "loaded", "revision": instance.revision}
            except Exception as exc:
                logger.warning("History {} unavailable ({})", self.name, type(exc).__name__)
                instance = None
                state = {"state": "failed", "error": type(exc).__name__}
            self._loaded = key, instance
            self._status = state
            return instance


def retrieval_status():
    from .memory_semantics import local_encoder
    from .memory_rerank import local_reranker

    return {"encoder": local_encoder.status(), "reranker": local_reranker.status()}
