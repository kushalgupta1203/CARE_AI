"""Embedding models behind a small interface so tests can swap in a fast fake."""

from __future__ import annotations

import hashlib
import re
import threading
from typing import Protocol

import numpy as np

from backend.core.config import get_settings


class Embedder(Protocol):
    dim: int

    def embed(self, texts: list[str]) -> np.ndarray:
        """Return L2-normalised float32 vectors of shape ``(len(texts), dim)``."""
        ...


class SentenceTransformerEmbedder:
    """Sentence Transformers model, loaded lazily on first use."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()
        self._dim: int | None = None

    def _load(self):
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(self.model_name)
                getter = getattr(
                    self._model, "get_embedding_dimension", None
                ) or self._model.get_sentence_embedding_dimension
                self._dim = int(getter())
        return self._model

    @property
    def dim(self) -> int:
        self._load()
        assert self._dim is not None
        return self._dim

    def embed(self, texts: list[str]) -> np.ndarray:
        model = self._load()
        vectors = model.encode(
            texts, batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return np.asarray(vectors, dtype="float32")


class HashEmbedder:
    """Deterministic bag-of-words hashing embedder. Texts that share words get a high
    cosine similarity. Used for tests and offline development, not for production."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def embed(self, texts: list[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype="float32")
        for i, text in enumerate(texts):
            for word in re.findall(r"[a-z0-9]+", text.lower()):
                digest = hashlib.md5(word.encode()).digest()
                out[i, int.from_bytes(digest[:4], "big") % self.dim] += 1.0
            norm = np.linalg.norm(out[i])
            if norm:
                out[i] /= norm
        return out


_embedder: Embedder | None = None
_lock = threading.Lock()


def get_embedder() -> Embedder:
    global _embedder
    with _lock:
        if _embedder is None:
            _embedder = SentenceTransformerEmbedder(get_settings().embedding_model)
        return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Override the process-wide embedder (tests). ``None`` resets to the default."""
    global _embedder
    with _lock:
        _embedder = embedder
