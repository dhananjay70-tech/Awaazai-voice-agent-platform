"""Knowledge base API end to end: real routes, real SQLite database, real ingestion code.

Only the two network edges are replaced: the Gemini embedding call (FakeEmbedder) and outbound HTTP for websites
(httpx.MockTransport behind the real SSRF-checking SafeFetcher). Background processing runs inside the request in
TestClient, so a source is already `ready` (or `failed`) when the upload response has been received.
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.errors import EmbeddingProviderError
from app.main import create_app
from app.models.knowledge import KnowledgeChunk, KnowledgeSource
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings
from tests.knowledge_fakes import FakeEmbedder, html_page, make_fetcher, make_pdf

API = "/api/v1"
FAQ = (
    "Our refund policy: customers may return any product within 30 days for a full refund.\n\n"
    "Shipping: orders are delivered within 5 business days across India.\n\n"
    "Support hours: our team is available Monday to Friday, 9am to 6pm IST."
)


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def web_handler():
    state = {"calls": 0, "handler": lambda request: httpx.Response(200, headers={"content-type": "text/html"}, content=html_page())}

    def handler(request):
        state["calls"] += 1
        return state["handler"](request)

    handler.state = state
    return handler


def build_client(database, embedder, web_handler, **settings_overrides) -> TestClient:
    # The fake embedder is lexical, so it needs a lower similarity floor than real Gemini vectors (see the live test).
    settings_overrides.setdefault("knowledge_min_score", 0.1)
    app = create_app(
        settings=make_settings(**settings_overrides),
        database=database,
        embedding_provider=embedder,
        fetcher=make_fetcher(web_handler),
    )
    return TestClient(app)


@pytest.fixture
def kb(database, embedder, web_handler):
    with build_client(database, embedder, web_handler, rate_limit_enabled=False) as client:
        yield client


@pytest.fixture
def alice(kb):
    return auth_headers(kb, "alice@example.com")


@pytest.fixture
def bob(kb):
    return auth_headers(kb, "bob@example.com")


def upload(client, headers, name="faq.txt", content=FAQ.encode(), **form):
    return client.post(f"{API}/knowledge/sources/upload", headers=headers, files={"file": (name, content)}, data=form)


def make_agent(client, headers, name="Support Bot"):
    return client.post(f"{API}/agents", headers=headers, json={**AGENT_PAYLOAD, "name": name}).json()["id"]


def search(client, headers, query, **body):
    return client.post(f"{API}/knowledge/search", headers=headers, json={"query": query, **body})


# ------------------------------------------------------------------ upload and ingestion


def test_upload_txt_is_chunked_embedded_and_stored(kb, alice, embedder, database):
    response = upload(kb, alice)
    assert response.status_code == 202
    body = response.json()
    assert body["kind"] == "file" and body["name"] == "faq.txt" and body["agent_ids"] == []
    assert "content_text" not in body and "embedding" not in body

    detail = kb.get(f"{API}/knowledge/sources/{body['id']}", headers=alice).json()
    assert detail["status"] == "ready" and detail["chunk_count"] >= 1 and detail["error_message"] is None
    assert detail["preview"].startswith("Our refund policy") and detail["char_count"] == len(detail["preview"])
    assert detail["processed_at"] is not None and detail["content_type"] == "text/plain"
    assert len(embedder.document_calls) == 1

    with database.open_session() as db:
        rows = db.query(KnowledgeChunk).all()
        assert len(rows) == detail["chunk_count"]
        assert all(len(row.embedding) == 768 for row in rows)


def test_upload_csv_and_pdf(kb, alice):
    csv_response = upload(kb, alice, "prices.csv", b"item,price\nCoffee,3\nTea,2\n")
    pdf_response = upload(kb, alice, "policy.pdf", make_pdf("Warranty lasts two years from purchase"))
    assert csv_response.json()["status"] in ("queued", "ready")
    listed = {s["name"]: s for s in kb.get(f"{API}/knowledge/sources", headers=alice).json()}
    assert listed["prices.csv"]["status"] == "ready" and listed["prices.csv"]["content_type"] == "text/csv"
    assert listed["policy.pdf"]["status"] == "ready" and listed["policy.pdf"]["content_type"] == "application/pdf"


@pytest.mark.parametrize(
    "name,content,status,code",
    [
        ("malware.exe", b"MZ\x90\x00", 415, "unsupported_file_type"),
        ("notes.docx", b"PK\x03\x04", 415, "unsupported_file_type"),
        ("fake.pdf", b"not a pdf at all", 422, "invalid_file"),
        ("empty.txt", b"", 422, "invalid_file"),
        ("binary.txt", b"\x00\x01\x02\x03" * 100, 422, "invalid_file"),
    ],
)
def test_invalid_uploads_are_rejected_and_nothing_is_stored(kb, alice, name, content, status, code):
    response = upload(kb, alice, name, content)
    assert response.status_code == status and response.json()["error"]["code"] == code
    assert kb.get(f"{API}/knowledge/sources", headers=alice).json() == []


def test_oversized_upload_is_rejected_by_content_length_before_reading(database, embedder, web_handler):
    with build_client(database, embedder, web_handler, rate_limit_enabled=False, knowledge_max_upload_bytes=2048) as client:
        headers = auth_headers(client)
        response = upload(client, headers, "big.txt", b"a" * 200_000)
        assert response.status_code == 413 and response.json()["error"]["code"] == "file_too_large"
        assert client.get(f"{API}/knowledge/sources", headers=headers).json() == []
        # A file within the limit still works.
        assert upload(client, headers, "ok.txt", b"small file with a few words").status_code == 202


def test_upload_requires_content_length(kb, alice):
    def chunked():
        yield b"--b\r\n"

    response = kb.post(
        f"{API}/knowledge/sources/upload",
        headers={**alice, "Content-Type": "multipart/form-data; boundary=b"},
        content=chunked(),
    )
    assert response.status_code == 411


def test_upload_requires_authentication(kb):
    assert kb.post(f"{API}/knowledge/sources/upload", files={"file": ("a.txt", b"hi")}).status_code == 401
    assert kb.get(f"{API}/knowledge/sources").status_code == 401
    assert kb.post(f"{API}/knowledge/search", json={"query": "x"}).status_code == 401


def test_a_file_that_extracts_to_too_many_chunks_fails_with_a_clear_message(database, embedder, web_handler):
    with build_client(database, embedder, web_handler, rate_limit_enabled=False, knowledge_max_chunks_per_source=2) as client:
        headers = auth_headers(client)
        response = upload(client, headers, "long.txt", ("lorem ipsum dolor sit amet " * 400).encode())
        detail = client.get(f"{API}/knowledge/sources/{response.json()['id']}", headers=headers).json()
        assert detail["status"] == "failed" and "too large to index" in detail["error_message"]
        assert client.get(f"{API}/knowledge/sources/{detail['id']}/chunks", headers=headers).json() == []


def test_source_quota(database, embedder, web_handler):
    with build_client(database, embedder, web_handler, rate_limit_enabled=False, knowledge_max_sources_per_user=2) as client:
        headers = auth_headers(client)
        assert upload(client, headers, "a.txt", b"first source").status_code == 202
        assert upload(client, headers, "b.txt", b"second source").status_code == 202
        blocked = upload(client, headers, "c.txt", b"third source")
        assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "knowledge_source_limit"


def test_embedding_failure_marks_the_source_failed_with_a_safe_message(kb, alice, embedder):
    embedder.fail_with = EmbeddingProviderError()
    response = upload(kb, alice)
    detail = kb.get(f"{API}/knowledge/sources/{response.json()['id']}", headers=alice).json()
    assert detail["status"] == "failed"
    assert detail["error_message"] == EmbeddingProviderError.message
    assert detail["chunk_count"] == 0


def test_unexpected_crash_during_processing_never_leaks_details(kb, alice, embedder):
    embedder.fail_with = RuntimeError("postgres://user:hunter2@10.0.0.9/db exploded")
    detail = kb.get(f"{API}/knowledge/sources/{upload(kb, alice).json()['id']}", headers=alice).json()
    assert detail["status"] == "failed"
    assert "hunter2" not in detail["error_message"] and "10.0.0.9" not in detail["error_message"]


def test_missing_embedding_key_is_reported_exactly_not_faked(database, web_handler):
    app = create_app(settings=make_settings(rate_limit_enabled=False), database=database, fetcher=make_fetcher(web_handler))
    with TestClient(app) as client:
        headers = auth_headers(client)
        response = upload(client, headers)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "embedding_not_configured"
        assert "GEMINI_API_KEY" in response.json()["error"]["message"]
        assert client.post(f"{API}/knowledge/sources/website", headers=headers, json={"url": "https://example.com"}).status_code == 503
        assert search(client, headers, "anything").json() == {"searched_sources": 0, "attached_sources": 0, "strict": True, "results": [], "focus": []}  # nothing to search
        assert client.get(f"{API}/knowledge/sources", headers=headers).json() == []  # nothing half-created


# ------------------------------------------------------------------ websites


def test_website_is_fetched_extracted_and_indexed(kb, alice, web_handler):
    response = kb.post(f"{API}/knowledge/sources/website", headers=alice, json={"url": "https://shop.example.com/pricing#top"})
    assert response.status_code == 202
    assert response.json()["url"] == "https://shop.example.com/pricing"  # fragment dropped
    detail = kb.get(f"{API}/knowledge/sources/{response.json()['id']}", headers=alice).json()
    assert detail["status"] == "ready" and detail["kind"] == "website"
    assert detail["name"] == "Acme Pricing"  # taken from <title> because no name was given
    assert "Pro plan costs 49 dollars" in detail["preview"]
    assert "alert(" not in detail["preview"] and "Menu" not in detail["preview"]
    assert web_handler.state["calls"] == 1


def test_website_with_custom_name_keeps_it(kb, alice):
    response = kb.post(f"{API}/knowledge/sources/website", headers=alice, json={"url": "https://example.com/", "name": "Pricing page"})
    assert kb.get(f"{API}/knowledge/sources/{response.json()['id']}", headers=alice).json()["name"] == "Pricing page"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/admin",
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://example.com/",
        "http://internal.example.com/",  # resolves to 10.0.0.5
        "http://rebind.example.com/",  # one public, one loopback answer
        "http://user:pw@example.com/",
        "https://example.com:6379/",
    ],
)
def test_website_ssrf_attempts_are_blocked_at_the_api(kb, alice, web_handler, url):
    response = kb.post(f"{API}/knowledge/sources/website", headers=alice, json={"url": url})
    assert response.status_code == 422 and response.json()["error"]["code"] == "url_not_allowed"
    assert web_handler.state["calls"] == 0  # no outbound request was ever made
    assert kb.get(f"{API}/knowledge/sources", headers=alice).json() == []


def test_redirect_to_internal_address_fails_the_source_without_leaking(kb, alice, web_handler):
    web_handler.state["handler"] = lambda request: httpx.Response(302, headers={"location": "http://169.254.169.254/latest/"})
    response = kb.post(f"{API}/knowledge/sources/website", headers=alice, json={"url": "https://evil.example.com/"})
    detail = kb.get(f"{API}/knowledge/sources/{response.json()['id']}", headers=alice).json()
    assert detail["status"] == "failed" and detail["chunk_count"] == 0
    assert web_handler.state["calls"] == 1  # only the first (public) hop was requested


def test_website_http_error_marks_failed(kb, alice, web_handler):
    web_handler.state["handler"] = lambda request: httpx.Response(500)
    response = kb.post(f"{API}/knowledge/sources/website", headers=alice, json={"url": "https://example.com/"})
    detail = kb.get(f"{API}/knowledge/sources/{response.json()['id']}", headers=alice).json()
    assert detail["status"] == "failed" and "HTTP 500" in detail["error_message"]


def test_same_website_cannot_be_added_twice_but_other_users_can(kb, alice, bob):
    body = {"url": "https://example.com/faq"}
    assert kb.post(f"{API}/knowledge/sources/website", headers=alice, json=body).status_code == 202
    again = kb.post(f"{API}/knowledge/sources/website", headers=alice, json=body)
    assert again.status_code == 409 and again.json()["error"]["code"] == "knowledge_source_exists"
    assert kb.post(f"{API}/knowledge/sources/website", headers=bob, json=body).status_code == 202


# ------------------------------------------------------------------ list, view, delete, reprocess


def test_list_view_chunks_and_name_filter(kb, alice):
    upload(kb, alice, "faq.txt")
    upload(kb, alice, "pricing.csv", b"plan,price\nPro,49\n")
    listed = kb.get(f"{API}/knowledge/sources", headers=alice).json()
    assert [s["name"] for s in listed] == ["pricing.csv", "faq.txt"]  # newest first
    assert [s["name"] for s in kb.get(f"{API}/knowledge/sources?q=PRIC", headers=alice).json()] == ["pricing.csv"]
    assert kb.get(f"{API}/knowledge/sources?q=%25", headers=alice).json() == []  # a literal % is not a wildcard
    chunks = kb.get(f"{API}/knowledge/sources/{listed[1]['id']}/chunks", headers=alice).json()
    assert chunks and chunks[0]["chunk_index"] == 0 and "refund policy" in chunks[0]["content"]
    assert set(chunks[0]) == {"id", "chunk_index", "content"}  # vectors are never exposed


def test_delete_removes_source_chunks_and_attachments(kb, alice, database):
    agent_id = make_agent(kb, alice)
    source = upload(kb, alice, agent_id=agent_id).json()
    assert kb.delete(f"{API}/knowledge/sources/{source['id']}", headers=alice).status_code == 204
    assert kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).status_code == 404
    assert kb.get(f"{API}/agents/{agent_id}/knowledge", headers=alice).json() == []
    with database.open_session() as db:
        assert db.query(KnowledgeChunk).count() == 0 and db.query(KnowledgeSource).count() == 0
    assert search(kb, alice, "refund", agent_id=agent_id).json() == {"searched_sources": 0, "attached_sources": 0, "strict": True, "results": [], "focus": []}
    assert kb.delete(f"{API}/knowledge/sources/{source['id']}", headers=alice).status_code == 404


def test_reprocess_file_rebuilds_chunks_from_stored_text(kb, alice, embedder, database):
    source = upload(kb, alice).json()
    before = embedder.document_calls[:]
    response = kb.post(f"{API}/knowledge/sources/{source['id']}/reprocess", headers=alice)
    assert response.status_code == 202
    detail = kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).json()
    assert detail["status"] == "ready" and len(embedder.document_calls) == len(before) + 1
    with database.open_session() as db:
        assert db.query(KnowledgeChunk).count() == detail["chunk_count"]  # replaced, not duplicated


def test_reprocess_recovers_a_failed_source(kb, alice, embedder):
    embedder.fail_with = EmbeddingProviderError()
    source = upload(kb, alice).json()
    assert kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).json()["status"] == "failed"
    embedder.fail_with = None
    kb.post(f"{API}/knowledge/sources/{source['id']}/reprocess", headers=alice)
    detail = kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).json()
    assert detail["status"] == "ready" and detail["error_message"] is None and detail["chunk_count"] >= 1


def test_reprocess_website_fetches_again(kb, alice, web_handler):
    source = kb.post(f"{API}/knowledge/sources/website", headers=alice, json={"url": "https://example.com/"}).json()
    web_handler.state["handler"] = lambda request: httpx.Response(
        200, headers={"content-type": "text/html"}, content=html_page(body="<p>New price is 99 dollars.</p>")
    )
    kb.post(f"{API}/knowledge/sources/{source['id']}/reprocess", headers=alice)
    detail = kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).json()
    assert "99 dollars" in detail["preview"] and web_handler.state["calls"] == 2


def test_reprocess_is_refused_while_processing(kb, alice, database):
    source = upload(kb, alice).json()
    with database.open_session() as db:
        db.query(KnowledgeSource).update({"status": "processing"})
        db.commit()
    response = kb.post(f"{API}/knowledge/sources/{source['id']}/reprocess", headers=alice)
    assert response.status_code == 409 and response.json()["error"]["code"] == "knowledge_source_busy"


def test_a_source_lost_in_processing_for_over_ten_minutes_can_be_reprocessed(kb, alice, database):
    from datetime import UTC, datetime, timedelta

    source = upload(kb, alice).json()
    with database.open_session() as db:
        db.query(KnowledgeSource).update({"status": "processing", "updated_at": datetime.now(UTC) - timedelta(minutes=11)})
        db.commit()
    assert kb.post(f"{API}/knowledge/sources/{source['id']}/reprocess", headers=alice).status_code == 202
    assert kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).json()["status"] == "ready"


# ------------------------------------------------------------------ search


def test_search_returns_the_relevant_chunk_first_with_scores(kb, alice):
    upload(kb, alice)
    results = search(kb, alice, "what is the refund policy for returns?").json()
    assert results["searched_sources"] == 1
    top = results["results"][0]
    assert "refund" in top["content"].lower() and top["source_name"] == "faq.txt"
    assert 0 < top["score"] <= 1
    scores = [hit["score"] for hit in results["results"]]
    assert scores == sorted(scores, reverse=True)


def test_search_drops_irrelevant_matches(kb, alice):
    upload(kb, alice)
    result = search(kb, alice, "quantum chromodynamics lattice gauge").json()
    assert result["searched_sources"] == 1 and result["results"] == []


def test_search_with_no_sources_says_so(kb, alice):
    assert search(kb, alice, "anything").json() == {"searched_sources": 0, "attached_sources": 0, "strict": True, "results": [], "focus": []}


def test_search_validates_input(kb, alice):
    assert search(kb, alice, "   ").status_code == 422
    assert kb.post(f"{API}/knowledge/search", headers=alice, json={"query": "x" * 1001}).status_code == 422
    assert kb.post(f"{API}/knowledge/search", headers=alice, json={"query": "x", "top_k": 0}).status_code == 422
    agent_id = make_agent(kb, alice)
    both = search(kb, alice, "x", agent_id=agent_id, source_ids=[agent_id])
    assert both.status_code == 422


def test_embedding_outage_during_search_is_a_clear_error(kb, alice, embedder):
    upload(kb, alice)
    embedder.fail_with = EmbeddingProviderError()
    response = search(kb, alice, "refund")
    assert response.status_code == 502 and response.json()["error"]["code"] == "embedding_failed"


def test_sources_still_processing_or_failed_are_not_searched(kb, alice, embedder, database):
    embedder.fail_with = EmbeddingProviderError()
    upload(kb, alice)
    embedder.fail_with = None
    assert search(kb, alice, "refund policy").json()["searched_sources"] == 0


# ------------------------------------------------------------------ agent-specific knowledge


def test_agents_only_see_their_own_attached_knowledge(kb, alice):
    support = make_agent(kb, alice, "Support")
    sales = make_agent(kb, alice, "Sales")
    upload(kb, alice, "faq.txt", FAQ.encode(), agent_id=support)
    upload(kb, alice, "pricing.txt", b"The Pro plan costs 49 dollars per month. Enterprise pricing is custom.", agent_id=sales)

    support_hits = search(kb, alice, "How much does the Pro plan cost?", agent_id=support).json()
    sales_hits = search(kb, alice, "How much does the Pro plan cost?", agent_id=sales).json()
    assert {hit["source_name"] for hit in support_hits["results"]} <= {"faq.txt"}
    assert sales_hits["results"] and {hit["source_name"] for hit in sales_hits["results"]} == {"pricing.txt"}
    assert "49 dollars" in sales_hits["results"][0]["content"]
    assert support_hits["searched_sources"] == 1 and sales_hits["searched_sources"] == 1

    everything = search(kb, alice, "refund policy and Pro plan price").json()
    assert everything["searched_sources"] == 2


def test_attach_detach_and_listing(kb, alice):
    agent_id = make_agent(kb, alice)
    source = upload(kb, alice).json()
    assert kb.get(f"{API}/agents/{agent_id}/knowledge", headers=alice).json() == []

    attached = kb.put(f"{API}/agents/{agent_id}/knowledge/{source['id']}", headers=alice)
    assert attached.status_code == 200 and attached.json()["agent_ids"] == [agent_id]
    assert kb.put(f"{API}/agents/{agent_id}/knowledge/{source['id']}", headers=alice).status_code == 200  # idempotent
    assert [s["id"] for s in kb.get(f"{API}/agents/{agent_id}/knowledge", headers=alice).json()] == [source["id"]]
    assert [s["id"] for s in kb.get(f"{API}/knowledge/sources?agent_id={agent_id}", headers=alice).json()] == [source["id"]]
    assert search(kb, alice, "refund policy", agent_id=agent_id).json()["results"]

    assert kb.delete(f"{API}/agents/{agent_id}/knowledge/{source['id']}", headers=alice).status_code == 204
    assert kb.delete(f"{API}/agents/{agent_id}/knowledge/{source['id']}", headers=alice).status_code == 204  # idempotent
    assert kb.get(f"{API}/agents/{agent_id}/knowledge", headers=alice).json() == []
    assert search(kb, alice, "refund policy", agent_id=agent_id).json() == {"searched_sources": 0, "attached_sources": 0, "strict": True, "results": [], "focus": []}
    assert kb.get(f"{API}/knowledge/sources", headers=alice).json()[0]["id"] == source["id"]  # the source itself remains


def test_one_source_can_serve_several_agents(kb, alice):
    first, second = make_agent(kb, alice, "A"), make_agent(kb, alice, "B")
    source = upload(kb, alice, agent_id=first).json()
    kb.put(f"{API}/agents/{second}/knowledge/{source['id']}", headers=alice)
    listed = kb.get(f"{API}/knowledge/sources", headers=alice).json()[0]
    assert set(listed["agent_ids"]) == {first, second}


# ------------------------------------------------------------------ authorization and isolation


def test_users_cannot_see_or_touch_each_others_sources(kb, alice, bob):
    source = upload(kb, alice).json()
    sid = source["id"]
    assert kb.get(f"{API}/knowledge/sources", headers=bob).json() == []
    for method, path in [
        ("get", f"/knowledge/sources/{sid}"),
        ("get", f"/knowledge/sources/{sid}/chunks"),
        ("post", f"/knowledge/sources/{sid}/reprocess"),
        ("delete", f"/knowledge/sources/{sid}"),
    ]:
        response = getattr(kb, method)(f"{API}{path}", headers=bob)
        assert response.status_code == 404, (method, path)
    assert kb.get(f"{API}/knowledge/sources/{sid}", headers=alice).status_code == 200  # still intact


def test_users_cannot_attach_foreign_sources_or_use_foreign_agents(kb, alice, bob):
    alice_agent = make_agent(kb, alice)
    bob_agent = make_agent(kb, bob, "Bob Bot")
    alice_source = upload(kb, alice).json()["id"]
    bob_source = upload(kb, bob, "bob.txt", b"bob private notes about secret project").json()["id"]

    assert kb.put(f"{API}/agents/{alice_agent}/knowledge/{bob_source}", headers=alice).status_code == 404  # foreign source
    assert kb.put(f"{API}/agents/{bob_agent}/knowledge/{alice_source}", headers=alice).status_code == 404  # foreign agent
    assert kb.get(f"{API}/agents/{alice_agent}/knowledge", headers=bob).status_code == 404
    assert kb.delete(f"{API}/agents/{alice_agent}/knowledge/{alice_source}", headers=bob).status_code == 404
    assert upload(kb, bob, "x.txt", b"hello there", agent_id=alice_agent).status_code == 404  # attach on upload
    assert kb.post(f"{API}/knowledge/sources/website", headers=bob, json={"url": "https://example.com/", "agent_id": alice_agent}).status_code == 404
    assert kb.get(f"{API}/knowledge/sources?agent_id={alice_agent}", headers=bob).status_code == 404


def test_search_never_returns_another_users_content(kb, alice, bob):
    upload(kb, alice, "alice.txt", b"Alice confidential merger plan: acquire Contoso in March.")
    bob_agent = make_agent(kb, bob, "Bob Bot")
    upload(kb, bob, "bob.txt", b"Bob lunch menu: pasta on Monday.", agent_id=bob_agent)

    query = "confidential merger plan acquire Contoso"
    assert search(kb, bob, query).json()["results"] == []
    assert search(kb, bob, query, agent_id=bob_agent).json()["results"] == []
    # Even naming Alice's agent or source ids directly yields 404, not data.
    alice_agent = make_agent(kb, alice)
    alice_source = kb.get(f"{API}/knowledge/sources", headers=alice).json()[0]["id"]
    assert search(kb, bob, query, agent_id=alice_agent).status_code == 404
    assert search(kb, bob, query, source_ids=[alice_source]).status_code == 404
    assert search(kb, alice, query).json()["results"][0]["source_name"] == "alice.txt"


def test_deleting_an_agent_stops_its_knowledge_but_keeps_sources(kb, alice):
    agent_id = make_agent(kb, alice)
    source = upload(kb, alice, agent_id=agent_id).json()
    assert kb.delete(f"{API}/agents/{agent_id}", headers=alice).status_code == 204
    assert kb.get(f"{API}/knowledge/sources/{source['id']}", headers=alice).status_code == 200
    assert search(kb, alice, "refund policy", agent_id=agent_id).status_code == 404


def test_knowledge_writes_are_rate_limited_per_user(database, embedder, web_handler):
    with build_client(database, embedder, web_handler, rate_limit_knowledge_write_max=2) as client:
        headers = auth_headers(client)
        assert upload(client, headers, "a.txt", b"first").status_code == 202
        assert upload(client, headers, "b.txt", b"second").status_code == 202
        limited = upload(client, headers, "c.txt", b"third")
        assert limited.status_code == 429 and "Retry-After" in limited.headers


def test_security_headers_and_no_secrets_in_errors(kb, alice):
    response = upload(kb, alice, "x.exe", b"MZ")
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert "gemini" not in response.text.lower()


# ------------------------------------------------------------------ whole-document questions (resume-style)

RESUME_LIKE = "\n\n".join(
    f"{title}\n" + " ".join(f"{title.lower()} detail{i} about work and results." for i in range(14))
    for title in ["EDUCATION", "SKILLS", "EXPERIENCE", "PROJECTS ALPHA", "PROJECTS BETA", "AWARDS"]
)


def test_a_short_multi_section_document_is_fully_retrievable_for_broad_questions(kb, alice, embedder, database):
    agent_id = make_agent(kb, alice)
    upload(kb, alice, "resume.txt", RESUME_LIKE.encode(), agent_id=agent_id)
    with database.open_session() as db:
        stored = db.query(KnowledgeChunk).count()
    assert 4 <= stored <= 8
    result = search(kb, alice, "what projects and awards and education and skills are listed", agent_id=agent_id).json()
    assert result["searched_sources"] == 1
    assert len(result["results"]) == min(stored, 6)  # the default depth covers a whole short document
    text = " ".join(hit["content"] for hit in result["results"])
    assert all(word in text for word in ("EDUCATION", "SKILLS", "PROJECTS"))


def test_search_and_indexing_leave_safe_diagnostics(kb, alice, caplog):
    import logging

    agent_id = make_agent(kb, alice)
    with caplog.at_level(logging.INFO):
        upload(kb, alice, "resume.txt", RESUME_LIKE.encode(), agent_id=agent_id)
        search(kb, alice, "what are my skills", agent_id=agent_id)
    indexed = next(r.getMessage() for r in caplog.records if "knowledge indexed" in r.getMessage())
    assert "text_chars=" in indexed and "chunks=" in indexed and "dims=768" in indexed
    searched = next(r.getMessage() for r in caplog.records if "knowledge search" in r.getMessage())
    assert "ready_sources=1" in searched and "source_ids=[" in searched and "scores=[" in searched
    assert "what are my skills" not in caplog.text and "detail1 about work" not in caplog.text  # no question or content


def test_default_search_depth_is_six():
    assert make_settings().knowledge_search_top_k == 6


# ------------------------------------------------------------------ agent-scoped grounding (resume vs website, strict flag)

RESUME = (
    "Rishav Kumar. Education: B.Tech Computer Science.\n\n"
    "Competitive programming: LeetCode rating 1850, solved 600 problems.\n\n"
    "Experience: backend intern building FastAPI services."
)
SQUADSTACK = (
    "SquadStack is a company that trains sales teams. SquadStack runs a voice-based sales training marketplace.\n\n"
    "SquadStack pricing: plans are customised per customer."
)


def _two_agents(kb, alice):
    guru, squad = make_agent(kb, alice, "Guru Ji"), make_agent(kb, alice, "SquadStack")
    resume = upload(kb, alice, "resume.txt", RESUME.encode(), agent_id=guru).json()
    site = upload(kb, alice, "squadstack.txt", SQUADSTACK.encode(), agent_id=squad).json()
    return guru, squad, resume, site


def test_new_sources_are_not_attached_to_any_agent_automatically(kb, alice):
    guru = make_agent(kb, alice, "Guru Ji")
    source = upload(kb, alice, "resume.txt", RESUME.encode()).json()  # uploaded in the library, not for an agent
    assert source["agent_ids"] == []
    body = search(kb, alice, "LeetCode rating", agent_id=guru).json()
    assert body["results"] == [] and body["searched_sources"] == 0 and body["attached_sources"] == 0


def test_resume_agent_gets_resume_facts_and_never_the_other_agents_website(kb, alice):
    guru, squad, resume, site = _two_agents(kb, alice)
    hits = search(kb, alice, "What is my LeetCode rating?", agent_id=guru).json()["results"]
    assert hits and {hit["source_id"] for hit in hits} == {resume["id"]}
    assert any("1850" in hit["content"] for hit in hits)
    other = search(kb, alice, "What does SquadStack do?", agent_id=guru).json()
    assert site["id"] not in {hit["source_id"] for hit in other["results"]}
    assert not any("SquadStack" in hit["content"] for hit in other["results"])


def test_website_agent_uses_its_own_source_only(kb, alice):
    guru, squad, resume, site = _two_agents(kb, alice)
    hits = search(kb, alice, "What does SquadStack do for sales training?", agent_id=squad).json()["results"]
    assert hits and {hit["source_id"] for hit in hits} == {site["id"]}
    leaked = search(kb, alice, "LeetCode rating", agent_id=squad).json()["results"]
    assert resume["id"] not in {hit["source_id"] for hit in leaked}


def test_a_fact_missing_from_the_attached_source_returns_nothing_to_quote(kb, alice):
    guru, _, _, _ = _two_agents(kb, alice)
    body = search(kb, alice, "What is my Codeforces rating and Kubernetes certification?", agent_id=guru).json()
    assert body["searched_sources"] == 1  # it WAS searched ...
    assert not any("Codeforces" in hit["content"] for hit in body["results"])  # ... and nothing invented is returned


def test_detaching_a_source_excludes_it_from_the_very_next_search(kb, alice):
    guru, _, resume, _ = _two_agents(kb, alice)
    assert search(kb, alice, "LeetCode rating", agent_id=guru).json()["results"]
    assert kb.delete(f"{API}/agents/{guru}/knowledge/{resume['id']}", headers=alice).status_code == 204
    body = search(kb, alice, "LeetCode rating", agent_id=guru).json()
    assert body["results"] == [] and body["searched_sources"] == 0
    assert kb.put(f"{API}/agents/{guru}/knowledge/{resume['id']}", headers=alice).status_code == 200
    assert search(kb, alice, "LeetCode rating", agent_id=guru).json()["results"]


def test_search_chunks_filters_by_agent_attachment_inside_the_database_query(kb, alice, embedder, database):
    """Even if a caller hands search_chunks another agent's source id, the query's own attachment filter excludes it."""
    import uuid

    from sqlalchemy import select

    from app.models.knowledge import KnowledgeSource
    from app.services.knowledge.retrieval import search_chunks

    guru, squad, resume, site = _two_agents(kb, alice)
    with database.open_session() as db:
        owner_id = db.scalar(select(KnowledgeSource.owner_id).where(KnowledgeSource.id == uuid.UUID(resume["id"])))
        both = [uuid.UUID(resume["id"]), uuid.UUID(site["id"])]
        scoped = search_chunks(db, embedder, owner_id=owner_id, source_ids=both, query="SquadStack sales training",
                               top_k=10, min_score=0.0, agent_id=uuid.UUID(guru))
        assert {hit.source_id for hit in scoped} == {uuid.UUID(resume["id"])}
        unscoped = search_chunks(db, embedder, owner_id=owner_id, source_ids=both, query="SquadStack sales training",
                                 top_k=10, min_score=0.0)
        assert uuid.UUID(site["id"]) in {hit.source_id for hit in unscoped}


def test_citations_are_the_stored_chunks(kb, alice):
    """Every hit's chunk_id/source_id/content corresponds to a real stored chunk of that source: nothing is fabricated."""
    guru, _, resume, _ = _two_agents(kb, alice)
    hits = search(kb, alice, "LeetCode rating", agent_id=guru).json()["results"]
    stored = {c["id"]: c for c in kb.get(f"{API}/knowledge/sources/{resume['id']}/chunks?limit=100", headers=alice).json()}
    assert hits
    for hit in hits:
        assert hit["source_id"] == resume["id"] and hit["source_name"] == "resume.txt"
        assert hit["chunk_id"] in stored and hit["content"] in stored[hit["chunk_id"]]["content"]


def test_attached_sources_counts_unready_ones_so_failure_is_not_hidden(kb, alice, embedder):
    guru = make_agent(kb, alice, "Guru Ji")
    embedder.fail_with = EmbeddingProviderError()
    assert upload(kb, alice, "resume.txt", RESUME.encode(), agent_id=guru).json()["status"] in ("queued", "processing", "failed")
    embedder.fail_with = None
    body = search(kb, alice, "LeetCode rating", agent_id=guru).json()
    assert body["attached_sources"] == 1 and body["searched_sources"] == 0 and body["results"] == []


def test_strict_grounding_is_on_by_default_and_can_be_changed_per_agent(kb, alice):
    guru, squad = make_agent(kb, alice, "Guru Ji"), make_agent(kb, alice, "SquadStack")
    assert kb.get(f"{API}/agents/{guru}", headers=alice).json()["knowledge_strict"] is True
    assert kb.patch(f"{API}/agents/{guru}", headers=alice, json={"knowledge_strict": False}).json()["knowledge_strict"] is False
    assert search(kb, alice, "anything", agent_id=guru).json()["strict"] is False
    assert search(kb, alice, "anything", agent_id=squad).json()["strict"] is True
    assert kb.patch(f"{API}/agents/{guru}", headers=alice, json={"knowledge_strict": None}).status_code == 422


def test_another_users_agent_cannot_be_searched(kb, alice, bob):
    guru, _, _, _ = _two_agents(kb, alice)
    assert search(kb, bob, "LeetCode rating", agent_id=guru).status_code == 404
    assert kb.patch(f"{API}/agents/{guru}", headers=bob, json={"knowledge_strict": False}).status_code == 404
    assert kb.post(f"{API}/knowledge/search", json={"query": "x", "agent_id": guru}).status_code in (401, 403)
