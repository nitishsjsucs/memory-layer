"""Local text embeddings for semantic search. Nothing leaves the machine.

FastEmbedder runs a small ONNX model (BAAI/bge-small-en-v1.5, 384 dimensions) on the CPU. The model is downloaded once
into the shared cache (~/.cache/memorylayer/models). If it cannot be loaded (for example offline on first use),
memoryd falls back to keyword search.

HashEmbedder is a deterministic stand-in for tests: a hashed bag of words. It has no notion of meaning, only shared
words, so tests use it for the plumbing (scope, fusion, storage) and the real model for paraphrase checks.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import struct
import threading
from pathlib import Path

DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"


def pack(vec) -> bytes:
    return struct.pack(f"{len(vec)}f", *vec)


class Embedder:
    model: str = ""
    dim: int = 0

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    def embed_query(self, text: str) -> list[float]:
        raise NotImplementedError


class HashEmbedder(Embedder):
    model = "hash-64"
    dim = 64

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for w in re.findall(r"\w{2,}", text.lower()):
            h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=4).digest(), "little")
            v[h % self.dim] += 1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]

    def embed_passages(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


class FastEmbedder(Embedder):
    dim = 384

    def __init__(self, model: str = DEFAULT_MODEL, cache_dir: Path | None = None):
        self.model = model
        self.cache_dir = cache_dir or Path(os.environ.get("MEMORYLAYER_MODELS", "~/.cache/memorylayer/models")).expanduser()
        self._m = None
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._m is None:
                from fastembed import TextEmbedding

                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._m = TextEmbedding(model_name=self.model, cache_dir=str(self.cache_dir))
            return self._m

    def embed_passages(self, texts):
        return [list(map(float, v)) for v in self._load().passage_embed(texts)]

    def embed_query(self, text):
        return list(map(float, next(iter(self._load().query_embed([text])))))


def load_embedder(search: str, model: str = DEFAULT_MODEL) -> Embedder | None:
    """The embedder for `search` = hybrid, or None for keyword-only. Loads the model now so failures show at start-up."""
    if search != "hybrid":
        return None
    try:
        e = FastEmbedder(model)
        e.embed_query("warm up")
        return e
    except Exception as exc:  # offline on first use, missing runtime, ...
        print(f"memoryd: semantic search unavailable ({exc.__class__.__name__}: {exc}); using keyword search", flush=True)
        return None
