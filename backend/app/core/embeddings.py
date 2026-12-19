import hashlib
import math
import re
from typing import Protocol

_TOKEN_RE = re.compile(r"[a-z0-9_+#.-]+", re.IGNORECASE)


class EmbeddingError(Exception):
    """Raised when an embedding provider cannot generate embeddings."""


class EmbeddingProvider(Protocol):
    provider_name: str
    model_name: str
    model_version: str
    dimension: int

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbeddingProvider:
    """Deterministic 384-dimensional local embedding provider with zero external API calls.

    Uses signed feature hashing over unigrams and character trigrams, L2-normalized
    for cosine similarity with pgvector. Replaceable via EmbeddingProvider protocol.
    """

    provider_name = "hashing_384"
    model_name = "rolebridge-hash-384"
    model_version = "1.0.0"
    dimension = 384

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = _TOKEN_RE.findall(text.lower())
        if not tokens:
            return vec

        for tok in tokens:
            h = hashlib.sha256(f"u:{tok}".encode()).digest()
            idx = int.from_bytes(h[:4], "big") % self.dimension
            sign = 1.0 if (h[4] & 1) == 0 else -1.0
            vec[idx] += sign

            if len(tok) >= 3:
                for i in range(len(tok) - 2):
                    tri = tok[i : i + 3]
                    th = hashlib.sha256(f"c:{tri}".encode()).digest()
                    tidx = int.from_bytes(th[:4], "big") % self.dimension
                    tsign = 1.0 if (th[4] & 1) == 0 else -1.0
                    vec[tidx] += 0.35 * tsign

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0.0:
            vec = [round(v / norm, 6) for v in vec]
        return vec

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


def get_embedding_provider(provider_name: str | None = None) -> EmbeddingProvider:
    from app.core.config import get_settings

    name = provider_name or get_settings().embedding_provider
    if name == "hashing_384":
        return HashingEmbeddingProvider()
    raise EmbeddingError(f"Configured embedding provider '{name}' is unavailable.")
