"""Text embeddings for similar-incident search (Phase 5).

`gemini` uses Google's embedding model (its free tier has its own, larger quota than generation).
`local` is a deterministic hashing embedder: no network and no quota, good enough to match error
signatures that share most of their words, and what tests use. Rows remember which model embedded them,
and search only compares vectors from the same model.
"""

import hashlib
import math
import re
from typing import Protocol

from app.config import get_settings
from app.db.vector import EMBEDDING_DIM

_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]+")  # bare numbers (line numbers, counts) are noise
# Noise that differs between occurrences of the same error: hex ids, line numbers, durations.
_NOISE = re.compile(r"\b(0x)?[0-9a-f]{7,}\b|\b\d+(\.\d+)?(ms|s)\b", re.IGNORECASE)


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


class HashingEmbedder:
    """Feature hashing over words and word pairs, L2-normalised."""

    name = "local-hash-v1"

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vector = [0.0] * EMBEDDING_DIM
            words = [w.lower() for w in _TOKEN.findall(_NOISE.sub(" ", text))]
            features = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
            for feature in features:
                digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
                index = int.from_bytes(digest[:4], "big") % EMBEDDING_DIM
                sign = 1.0 if digest[4] & 1 else -1.0
                vector[index] += sign
            out.append(_normalize(vector))
        return out


class GeminiEmbedder:
    def __init__(self) -> None:
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        from app.llm.gemini import _api_key

        s = get_settings()
        self.name = s.gemini_embedding_model
        self._client = GoogleGenerativeAIEmbeddings(
            model=f"models/{s.gemini_embedding_model}", google_api_key=_api_key()
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = self._client.embed_documents(
            texts, task_type="SEMANTIC_SIMILARITY", output_dimensionality=EMBEDDING_DIM
        )
        return [_normalize(list(v)) for v in vectors]  # truncated Gemini vectors must be re-normalised


def get_embedder() -> Embedder:
    s = get_settings()
    mode = s.embedding_provider
    if mode == "auto":
        mode = "gemini" if s.gemini_api_key and s.gemini_api_key.get_secret_value() else "local"
    return GeminiEmbedder() if mode == "gemini" else HashingEmbedder()


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=False))  # inputs are normalised
