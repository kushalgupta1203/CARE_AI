"""FAISS vector store with on-disk persistence.

FAISS only maps vectors to integer IDs. Everything else (text, metadata, access
control) lives in MongoDB ``knowledge_chunks``, keyed by the same ``faiss_id``.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import faiss
import numpy as np

from backend.core.config import Settings, get_settings


class FaissStore:
    INDEX_FILE = "index.faiss"

    def __init__(self, directory: Path, dim: int) -> None:
        self.directory = directory
        self.dim = dim
        self._lock = threading.RLock()
        self._index = self._new_index()
        self._load()

    def _new_index(self) -> faiss.Index:
        return faiss.IndexIDMap2(faiss.IndexFlatIP(self.dim))  # cosine on normalised vectors

    @property
    def path(self) -> Path:
        return self.directory / self.INDEX_FILE

    def _load(self) -> None:
        if self.path.is_file():
            index = faiss.read_index(str(self.path))
            if index.d != self.dim:
                # Embedding model changed; the index must be rebuilt from MongoDB chunks.
                self._index = self._new_index()
                return
            self._index = index

    def save(self) -> None:
        """Persist atomically (write temp file, then rename)."""
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            faiss.write_index(self._index, str(tmp))
            os.replace(tmp, self.path)

    @property
    def count(self) -> int:
        return int(self._index.ntotal)

    def add(self, ids: list[int], vectors: np.ndarray) -> None:
        if len(ids) != len(vectors):
            raise ValueError("ids and vectors must have the same length")
        if not len(ids):
            return
        with self._lock:
            self._index.add_with_ids(
                np.ascontiguousarray(vectors, dtype="float32"), np.asarray(ids, dtype="int64")
            )
            self.save()

    def remove(self, ids: list[int]) -> int:
        if not ids:
            return 0
        with self._lock:
            removed = int(self._index.remove_ids(np.asarray(ids, dtype="int64")))
            self.save()
            return removed

    def reset(self) -> None:
        with self._lock:
            self._index = self._new_index()
            self.save()

    def search(self, vector: np.ndarray, k: int) -> list[tuple[int, float]]:
        """Return up to ``k`` ``(faiss_id, cosine_score)`` pairs, best first."""
        with self._lock:
            if self._index.ntotal == 0:
                return []
            k = min(k, int(self._index.ntotal))
            scores, ids = self._index.search(
                np.ascontiguousarray(vector.reshape(1, -1), dtype="float32"), k
            )
        return [(int(i), float(s)) for i, s in zip(ids[0], scores[0], strict=True) if i != -1]


_stores: dict[tuple[str, int], FaissStore] = {}
_stores_lock = threading.Lock()


def get_store(dim: int, settings: Settings | None = None) -> FaissStore:
    """Return the process-wide store for the configured index directory."""
    settings = settings or get_settings()
    key = (str(settings.faiss_dir), dim)
    with _stores_lock:
        if key not in _stores:
            _stores[key] = FaissStore(settings.faiss_dir, dim)
        return _stores[key]


def clear_store_cache() -> None:
    with _stores_lock:
        _stores.clear()
