"""GeminiEmbeddingProvider against a fake SDK client (no network): batching, retries, error translation."""

import math
from types import SimpleNamespace

import pytest
from google.genai import errors as genai_errors

from app.core.errors import EmbeddingNotConfiguredError, EmbeddingProviderError, EmbeddingRateLimitedError
from app.models.knowledge import EMBEDDING_DIM
from app.services.knowledge.embeddings import (
    BATCH_SIZE,
    GeminiEmbeddingProvider,
    UnconfiguredEmbeddingProvider,
    build_embedding_provider,
)
from tests.conftest import make_settings


class FakeModels:
    def __init__(self, script=None, dims=EMBEDDING_DIM):
        self.calls = []
        self.script = list(script or [])
        self.dims = dims

    def embed_content(self, *, model, contents, config):
        self.calls.append({"model": model, "contents": list(contents), "task": config.task_type, "dims": config.output_dimensionality})
        if self.script:
            action = self.script.pop(0)
            if isinstance(action, Exception):
                raise action
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[3.0] + [4.0] + [0.0] * (self.dims - 2)) for _ in contents])


def provider(models, **kwargs):
    sleeps = []
    instance = GeminiEmbeddingProvider(
        api_key="k", model="gemini-embedding-001", timeout_seconds=5, client=SimpleNamespace(models=models), sleep=sleeps.append, **kwargs
    )
    instance.sleeps = sleeps
    return instance


def api_error(code, cls=genai_errors.ClientError):
    return cls(code, {"error": {"message": "secret provider detail", "status": "X"}})


def test_documents_are_batched_and_use_the_document_task():
    models = FakeModels()
    vectors = provider(models).embed_documents([f"t{i}" for i in range(BATCH_SIZE * 2 + 5)])
    assert len(vectors) == BATCH_SIZE * 2 + 5
    assert [len(call["contents"]) for call in models.calls] == [BATCH_SIZE, BATCH_SIZE, 5]
    assert {call["task"] for call in models.calls} == {"RETRIEVAL_DOCUMENT"}
    assert models.calls[0]["dims"] == EMBEDDING_DIM and models.calls[0]["model"] == "gemini-embedding-001"


def test_query_uses_the_query_task():
    models = FakeModels()
    provider(models).embed_query("what is the price?")
    assert models.calls[0]["task"] == "RETRIEVAL_QUERY"


def test_vectors_are_normalised_to_unit_length():
    vector = provider(FakeModels()).embed_query("x")
    assert len(vector) == EMBEDDING_DIM
    assert math.isclose(math.sqrt(sum(v * v for v in vector)), 1.0, rel_tol=1e-9)


def test_rate_limit_is_retried_then_succeeds():
    models = FakeModels(script=[api_error(429), api_error(429)])
    instance = provider(models)
    assert instance.embed_query("x")
    assert len(models.calls) == 3 and instance.sleeps == [2.0, 4.0]


def test_rate_limit_that_never_clears_is_reported_safely():
    models = FakeModels(script=[api_error(429)] * 5)
    with pytest.raises(EmbeddingRateLimitedError) as caught:
        provider(models).embed_query("x")
    assert "secret provider detail" not in caught.value.message
    assert len(models.calls) == 3


def test_bad_api_key_is_not_retried_and_hides_provider_text():
    models = FakeModels(script=[api_error(403)])
    with pytest.raises(EmbeddingProviderError) as caught:
        provider(models).embed_query("x")
    assert "GEMINI_API_KEY" in caught.value.message and "secret provider detail" not in caught.value.message
    assert len(models.calls) == 1


def test_unknown_model_is_reported_without_retry():
    with pytest.raises(EmbeddingProviderError, match="EMBEDDING_MODEL"):
        provider(FakeModels(script=[api_error(404)])).embed_query("x")


def test_server_error_is_retried():
    models = FakeModels(script=[api_error(503, genai_errors.ServerError)])
    assert provider(models).embed_query("x")
    assert len(models.calls) == 2


def test_network_failure_becomes_a_safe_error():
    with pytest.raises(EmbeddingProviderError) as caught:
        provider(FakeModels(script=[ConnectionError("10.0.0.1 unreachable")] * 3)).embed_query("x")
    assert "10.0.0.1" not in caught.value.message


def test_wrong_dimension_is_rejected_not_stored():
    with pytest.raises(EmbeddingProviderError):
        provider(FakeModels(dims=10)).embed_query("x")


def test_missing_embeddings_in_the_response_are_rejected():
    class Short(FakeModels):
        def embed_content(self, **kwargs):
            return SimpleNamespace(embeddings=[])

    with pytest.raises(EmbeddingProviderError):
        provider(Short()).embed_documents(["a", "b"])


def test_without_a_key_everything_fails_loudly_with_instructions():
    built = build_embedding_provider(make_settings())
    assert isinstance(built, UnconfiguredEmbeddingProvider) and not built.configured
    with pytest.raises(EmbeddingNotConfiguredError) as caught:
        built.embed_documents(["x"])
    assert "GEMINI_API_KEY" in caught.value.message
    with pytest.raises(EmbeddingNotConfiguredError):
        built.embed_query("x")


def test_with_a_key_the_real_provider_is_built_and_the_key_is_not_exposed():
    built = build_embedding_provider(make_settings(gemini_api_key="not-a-real-key-123"))
    assert isinstance(built, GeminiEmbeddingProvider) and built.configured
    assert "not-a-real-key-123" not in repr(make_settings(gemini_api_key="not-a-real-key-123"))
