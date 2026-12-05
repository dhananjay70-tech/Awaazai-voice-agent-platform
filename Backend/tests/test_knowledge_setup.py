"""Configuration, setup status and vector-dimension compatibility of the knowledge base."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.models.knowledge import EMBEDDING_DIM, EmbeddingType
from app.services.knowledge.embeddings import GeminiEmbeddingProvider, UnconfiguredEmbeddingProvider, build_embedding_provider
from tests.conftest import auth_headers, make_settings
from tests.knowledge_fakes import FakeEmbedder, make_fetcher

API = "/api/v1"
MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0003_knowledge_base.py"


def settings_from_env_file(tmp_path, text, monkeypatch) -> Settings:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(text, encoding="utf-8")
    return Settings(_env_file=env_file, jwt_secret="x" * 40)


def test_key_in_the_env_file_is_loaded_and_builds_the_real_provider(tmp_path, monkeypatch):
    settings = settings_from_env_file(tmp_path, "GEMINI_API_KEY=abc123-not-real\n", monkeypatch)
    assert settings.gemini_api_key.get_secret_value() == "abc123-not-real"
    provider = build_embedding_provider(settings)
    assert isinstance(provider, GeminiEmbeddingProvider) and provider.configured


@pytest.mark.parametrize("text", ["", "GEMINI_API_KEY=\n", "GEMINI_API_KEY=   \n", "OTHER=1\n"])
def test_missing_or_blank_key_means_not_configured(tmp_path, monkeypatch, text):
    settings = settings_from_env_file(tmp_path, text, monkeypatch)
    assert settings.gemini_api_key is None
    assert isinstance(build_embedding_provider(settings), UnconfiguredEmbeddingProvider)


def test_the_key_is_never_shown_in_settings_output():
    settings = make_settings(gemini_api_key="super-secret-key-value")
    assert "super-secret-key-value" not in repr(settings) and "super-secret-key-value" not in str(settings.model_dump())


def test_status_endpoint_reports_a_missing_key_with_setup_instructions(database):
    app = create_app(settings=make_settings(), database=database)  # no key
    with TestClient(app) as client:
        headers = auth_headers(client)
        body = client.get(f"{API}/knowledge/status", headers=headers).json()
        assert body["embeddings_configured"] is False and body["embedding_model"] is None
        assert "GEMINI_API_KEY" in body["setup_hint"] and "Backend/.env" in body["setup_hint"]
        assert body["dimensions"] == EMBEDDING_DIM
        assert client.get(f"{API}/knowledge/status").status_code == 401  # signed-in users only


def test_status_endpoint_reports_a_configured_provider(database):
    app = create_app(settings=make_settings(), database=database, embedding_provider=FakeEmbedder(), fetcher=make_fetcher(lambda r: None))
    with TestClient(app) as client:
        body = client.get(f"{API}/knowledge/status", headers=auth_headers(client)).json()
        assert body == {"embeddings_configured": True, "embedding_model": "fake-embedding", "dimensions": 768, "setup_hint": None}


def test_database_column_migration_and_embedder_all_use_the_same_dimension():
    assert EMBEDDING_DIM == 768
    assert EmbeddingType._variant_mapping["postgresql"].dim == EMBEDDING_DIM  # the pgvector column type
    migration = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r"^EMBEDDING_DIM = (\d+)$", migration, re.M).group(1) == str(EMBEDDING_DIM)
    assert "Vector(EMBEDDING_DIM)" in migration
    assert len(FakeEmbedder().embed_query("x")) == EMBEDDING_DIM


def test_the_provider_requests_exactly_the_stored_dimension():
    seen = {}

    class Models:
        def embed_content(self, *, model, contents, config):
            seen["dims"], seen["model"] = config.output_dimensionality, model
            from types import SimpleNamespace

            return SimpleNamespace(embeddings=[SimpleNamespace(values=[1.0] * EMBEDDING_DIM) for _ in contents])

    from types import SimpleNamespace

    provider = GeminiEmbeddingProvider(api_key="k", model="gemini-embedding-001", timeout_seconds=5, client=SimpleNamespace(models=Models()))
    provider.embed_query("x")
    assert seen == {"dims": EMBEDDING_DIM, "model": "gemini-embedding-001"}
