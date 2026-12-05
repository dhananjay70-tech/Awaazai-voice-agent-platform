"""Embedding provider interface and the Gemini implementation (official google-genai SDK).

Same provider and key as the VoiceAgent's Gemini text model. Provider error messages are never logged or returned
(they can echo request details); only the failure category and numeric HTTP code are. The key is only handed to the SDK.
"""

import logging
import math
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from app.core.errors import EmbeddingNotConfiguredError, EmbeddingProviderError, EmbeddingRateLimitedError
from app.models.knowledge import EMBEDDING_DIM

logger = logging.getLogger(__name__)

BATCH_SIZE = 50  # texts per embed_content request
MAX_ATTEMPTS = 3


class EmbeddingProvider(Protocol):
    model: str
    configured: bool

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """One EMBEDDING_DIM vector per text, in order. Raises the Embedding*Error types, never returns fakes."""
        ...

    def embed_query(self, text: str) -> list[float]: ...


class GeminiEmbeddingProvider:
    configured = True

    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        timeout_seconds: float,
        client: Any | None = None,  # tests inject a fake SDK client; production builds the real one
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        from google import genai
        from google.genai import types

        self.model = model
        self._types = types
        self._sleep = sleep
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000))
        )

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            vectors.extend(self._embed(list(texts[start : start + BATCH_SIZE]), "RETRIEVAL_DOCUMENT"))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._embed([text], "RETRIEVAL_QUERY")[0]

    def _embed(self, texts: list[str], task_type: str) -> list[list[float]]:
        config = self._types.EmbedContentConfig(task_type=task_type, output_dimensionality=EMBEDDING_DIM)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = self._client.models.embed_content(model=self.model, contents=texts, config=config)
                break
            except Exception as exc:  # noqa: BLE001 - everything is translated to a safe error type below
                error, retryable = self._translate(exc)
                if retryable and attempt < MAX_ATTEMPTS:
                    self._sleep(2.0 * attempt)
                    continue
                raise error from None
        embeddings = getattr(response, "embeddings", None) or []
        if len(embeddings) != len(texts):
            logger.warning("Embedding response size mismatch: expected=%d got=%d", len(texts), len(embeddings))
            raise EmbeddingProviderError()
        vectors = [_unit(list(item.values or [])) for item in embeddings]
        if any(len(vector) != EMBEDDING_DIM for vector in vectors):
            logger.warning("Embedding dimension mismatch: expected=%d", EMBEDDING_DIM)
            raise EmbeddingProviderError()
        return vectors

    @staticmethod
    def _translate(exc: Exception) -> tuple[Exception, bool]:
        """(safe error, worth retrying?)"""
        from google.genai import errors as genai_errors

        if isinstance(exc, genai_errors.APIError):
            code = getattr(exc, "code", None)
            logger.warning("Embedding call failed: http_code=%s", code)
            if code == 429:
                return EmbeddingRateLimitedError(), True
            if code in (401, 403) or code == 400 and "api key" in str(getattr(exc, "message", "")).lower():
                return EmbeddingProviderError("The embedding provider rejected the API key. Check GEMINI_API_KEY."), False
            if code == 404:
                return EmbeddingProviderError("The embedding model is not available. Check EMBEDDING_MODEL."), False
            return EmbeddingProviderError(), isinstance(exc, genai_errors.ServerError)
        logger.warning("Embedding call failed: type=%s", type(exc).__name__)
        return EmbeddingProviderError(), True  # network / timeout


def _unit(vector: list[float]) -> list[float]:
    """Reduced-dimension Gemini embeddings are not unit length: normalise so cosine and dot product agree."""
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


class UnconfiguredEmbeddingProvider:
    """Stands in when GEMINI_API_KEY is missing: every call fails loudly with instructions, nothing is faked."""

    model = "unconfigured"
    configured = False

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbeddingNotConfiguredError()

    def embed_query(self, text: str) -> list[float]:
        raise EmbeddingNotConfiguredError()


def build_embedding_provider(settings) -> EmbeddingProvider:
    if settings.gemini_api_key is None:
        return UnconfiguredEmbeddingProvider()
    return GeminiEmbeddingProvider(
        api_key=settings.gemini_api_key.get_secret_value(),
        model=settings.embedding_model,
        timeout_seconds=settings.embedding_timeout_seconds,
    )
