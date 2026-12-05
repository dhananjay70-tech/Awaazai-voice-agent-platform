"""LIVE end-to-end check of the knowledge base: real PostgreSQL + pgvector, real Gemini embeddings, real website fetch.

Opt-in because it uses the real database from Backend/.env and makes billable Gemini calls (a handful of tiny ones):

    $env:RUN_KNOWLEDGE_LIVE = "1"; $env:GEMINI_API_KEY = "<key>"; python -m pytest tests/test_knowledge_live.py -v -s

It creates one throw-away user (random e-mail), and always deletes it afterwards. Deleting the user also proves the
foreign keys cascade (sources, chunks and attachments disappear with it). Needs `alembic upgrade head` to have run.
"""

import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_KNOWLEDGE_LIVE") != "1" or not os.environ.get("GEMINI_API_KEY"),
    reason="set RUN_KNOWLEDGE_LIVE=1 and GEMINI_API_KEY to run the live knowledge base test",
)

API = "/api/v1"
POLICY = (
    "Acme Corp customer policies.\n\n"
    "Refunds: you can return any product within 30 days of delivery for a full refund, no questions asked. "
    "Refunds are sent to the original payment method within 5 to 7 business days.\n\n"
    "Shipping: standard delivery takes 3 to 5 working days anywhere in India. Express delivery is available "
    "in metro cities for an extra fee of 150 rupees and arrives the next day.\n\n"
    "Support hours: our helpdesk is open Monday to Friday from 9 AM to 6 PM Indian Standard Time. "
    "On weekends only email support is available.\n\n"
    "Warranty: every electronic item includes a two year manufacturer warranty covering defects."
)
CSV = b"plan,monthly_price,seats\nStarter,19 dollars,1\nPro,49 dollars,5\nEnterprise,custom quote,unlimited\n"


def wait_ready(client, headers, source_id, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        detail = client.get(f"{API}/knowledge/sources/{source_id}", headers=headers).json()
        if detail["status"] in ("ready", "failed"):
            return detail
        time.sleep(0.5)
    raise AssertionError("source did not finish processing")


@pytest.fixture(scope="module")
def live():
    settings = Settings()  # the real Backend/.env (database, JWT secret) + GEMINI_API_KEY from the environment
    assert settings.sqlalchemy_database_url is not None, "no database configured in Backend/.env"
    app = create_app(settings=settings)
    with TestClient(app) as client:
        email = f"live-{uuid.uuid4().hex[:12]}@example.com"
        password = "live-test-" + uuid.uuid4().hex
        assert client.post(f"{API}/auth/register", json={"email": email, "password": password}).status_code == 201
        token = client.post(f"{API}/auth/login", json={"email": email, "password": password}).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        try:
            yield client, headers, app
        finally:
            with app.state.database.engine.begin() as connection:
                connection.execute(text("DELETE FROM awaazai.users WHERE email = :email"), {"email": email})
            with app.state.database.engine.connect() as connection:
                left = connection.execute(
                    text("SELECT (SELECT count(*) FROM awaazai.knowledge_sources WHERE name IN ('policy.txt','plans.csv')"
                         " AND owner_id NOT IN (SELECT id FROM awaazai.users))")
                ).scalar()
            assert left == 0, "user deletion did not cascade to knowledge sources"


def test_live_ingest_and_semantic_search_with_real_embeddings(live):
    client, headers, app = live
    agent = client.post(
        f"{API}/agents", headers=headers,
        json={"name": "Live Support", "system_prompt": "You are Acme support.", "language": "en"},
    ).json()["id"]
    other_agent = client.post(
        f"{API}/agents", headers=headers,
        json={"name": "Live Sales", "system_prompt": "You are Acme sales.", "language": "en"},
    ).json()["id"]

    policy = client.post(
        f"{API}/knowledge/sources/upload", headers=headers,
        files={"file": ("policy.txt", POLICY.encode())}, data={"agent_id": agent},
    )
    plans = client.post(
        f"{API}/knowledge/sources/upload", headers=headers,
        files={"file": ("plans.csv", CSV)}, data={"agent_id": other_agent},
    )
    assert policy.status_code == 202 and plans.status_code == 202

    policy_detail = wait_ready(client, headers, policy.json()["id"])
    plans_detail = wait_ready(client, headers, plans.json()["id"])
    assert policy_detail["status"] == "ready", policy_detail["error_message"]
    assert plans_detail["status"] == "ready", plans_detail["error_message"]
    assert policy_detail["chunk_count"] >= 1

    # Vectors really are stored as pgvector(768) rows.
    with app.state.database.engine.connect() as connection:
        dims = connection.execute(
            text("SELECT vector_dims(embedding) FROM awaazai.knowledge_chunks WHERE source_id = :id LIMIT 1"),
            {"id": policy.json()["id"]},
        ).scalar()
    assert dims == 768

    def ask(query, **scope):
        response = client.post(f"{API}/knowledge/search", headers=headers, json={"query": query, **scope})
        assert response.status_code == 200, response.text
        hits = response.json()["results"]
        print(f"\n{query!r} {scope and 'scoped'}:", [(h["source_name"], h["score"]) for h in hits])
        return hits

    # Paraphrased questions (little word overlap with the text) must still find the right source.
    refunds = ask("Can I get my money back if I don't like what I bought?", agent_id=agent)
    assert refunds and "refund" in refunds[0]["content"].lower() and refunds[0]["source_name"] == "policy.txt"

    hours = ask("When can I talk to someone on the phone?", agent_id=agent)
    assert hours and "9 AM to 6 PM" in hours[0]["content"]

    # Agent-specific knowledge: the sales agent only has the plans CSV.
    price = ask("How much does the Pro plan cost per month?", agent_id=other_agent)
    assert price and price[0]["source_name"] == "plans.csv" and "49 dollars" in price[0]["content"]
    assert {h["source_name"] for h in ask("What is the refund policy?", agent_id=other_agent)} <= {"plans.csv"}

    # Unrelated question: nothing above the production similarity floor, so the agent will not be handed noise.
    unrelated = ask("What is the boiling point of tungsten in kelvin?", agent_id=agent)
    assert unrelated == [], "an unrelated question returned context; raise KNOWLEDGE_MIN_SCORE"

    # Reprocess replaces chunks in place.
    client.post(f"{API}/knowledge/sources/{policy.json()['id']}/reprocess", headers=headers)
    again = wait_ready(client, headers, policy.json()["id"])
    assert again["status"] == "ready" and again["chunk_count"] == policy_detail["chunk_count"]


def test_live_website_is_fetched_through_the_ssrf_guard(live):
    client, headers, _ = live
    blocked = client.post(f"{API}/knowledge/sources/website", headers=headers, json={"url": "http://169.254.169.254/latest/meta-data/"})
    assert blocked.status_code == 422 and blocked.json()["error"]["code"] == "url_not_allowed"
    blocked = client.post(f"{API}/knowledge/sources/website", headers=headers, json={"url": "http://localhost:8000/"})
    assert blocked.status_code == 422

    added = client.post(f"{API}/knowledge/sources/website", headers=headers, json={"url": "https://example.com/"})
    assert added.status_code == 202, added.text
    detail = wait_ready(client, headers, added.json()["id"])
    assert detail["status"] == "ready", detail["error_message"]
    assert detail["name"] == "Example Domain"  # the page <title>, because no name was given
    assert "documentation examples" in detail["preview"]
    hits = client.post(
        f"{API}/knowledge/search", headers=headers, json={"query": "domain used for illustrative examples in documents", "source_ids": [added.json()["id"]]}
    ).json()["results"]
    assert hits and hits[0]["source_name"]
