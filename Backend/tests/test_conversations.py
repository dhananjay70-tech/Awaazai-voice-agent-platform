"""Conversation history API: lifecycle, idempotency, ordering, filters, ownership isolation, export, retention."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.models.conversation import Conversation, ConversationMessage
from app.models.workflow import WorkflowExecution
from app.services.conversations import purge_expired
from tests.conftest import AGENT_PAYLOAD, auth_headers


def make_agent(client, headers, name="Support Bot") -> str:
    return client.post("/api/v1/agents", json={**AGENT_PAYLOAD, "name": name}, headers=headers).json()["id"]


def register(client, headers, session_id=None, agent_id=None, **extra):
    body = {"session_id": session_id or uuid.uuid4().hex, **({"agent_id": agent_id} if agent_id else {}), **extra}
    return client.post("/api/v1/conversations", json=body, headers=headers)


def say(client, headers, cid, key, role="user", content="hello", **extra):
    return client.post(f"/api/v1/conversations/{cid}/messages", json={"client_key": key, "role": role, "content": content, **extra}, headers=headers)


def test_requires_authentication(client):
    assert client.get("/api/v1/conversations").status_code == 401
    assert client.post("/api/v1/conversations", json={"session_id": "s"}).status_code == 401


def test_register_is_idempotent_per_session(client):
    h = auth_headers(client)
    agent = make_agent(client, h)
    first = register(client, h, "sess-1", agent)
    assert first.status_code == 201
    body = first.json()
    assert body["status"] == "in_progress" and body["agent_name"] == "Support Bot" and body["message_count"] == 0
    assert body["has_recording"] is False and body["outcome"] is None
    again = register(client, h, "sess-1", agent)
    assert again.status_code == 200 and again.json()["id"] == body["id"]
    assert client.get("/api/v1/conversations", headers=h).json()["total"] == 1


def test_register_rejects_someone_elses_agent(client):
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    agent = make_agent(client, alice)
    assert register(client, bob, agent_id=agent).status_code == 404


def test_register_without_agent_is_allowed(client):
    h = auth_headers(client)
    body = register(client, h).json()
    assert body["agent_id"] is None and body["agent_name"] is None


def test_full_lifecycle_messages_ordered_and_finalized(client):
    h = auth_headers(client)
    cid = register(client, h, started_at=(datetime.now(UTC) - timedelta(seconds=90)).isoformat()).json()["id"]
    assert say(client, h, cid, "t1:user", "user", "नमस्ते, mujhe help chahiye").status_code == 201
    assert say(client, h, cid, "t1:assistant", "assistant", "Sure, how can I help?",
               metadata={"tools": {"calls": [{"name": "calculator", "status": "success"}]}}).status_code == 201
    done = client.post(f"/api/v1/conversations/{cid}/finalize", json={"status": "completed"}, headers=h)
    assert done.status_code == 200
    assert done.json()["status"] == "completed" and 85 <= done.json()["duration_seconds"] <= 100
    detail = client.get(f"/api/v1/conversations/{cid}", headers=h).json()
    assert [m["sequence_number"] for m in detail["messages"]] == [1, 2]
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]
    assert detail["messages"][0]["content"] == "नमस्ते, mujhe help chahiye"
    assert detail["message_count"] == 2 and detail["ended_at"] is not None
    assert detail["tool_calls"] == [{"message_sequence": 2, "name": "calculator", "status": "success"}]


def test_duplicate_message_is_not_saved_twice(client, database):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    first = say(client, h, cid, "t1:assistant", "assistant", "Same reply")
    second = say(client, h, cid, "t1:assistant", "assistant", "Same reply")
    third = say(client, h, cid, "t1:assistant", "assistant", "A retry with other text must not overwrite")
    assert (first.status_code, second.status_code, third.status_code) == (201, 200, 200)
    assert second.json()["duplicate"] is True and second.json()["message"]["id"] == first.json()["message"]["id"]
    detail = client.get(f"/api/v1/conversations/{cid}", headers=h).json()
    assert detail["message_count"] == 1 and [m["content"] for m in detail["messages"]] == ["Same reply"]


def test_message_validation(client):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    assert say(client, h, cid, "k1", "system", "x").status_code == 422  # only user / assistant
    assert say(client, h, cid, "k2", "user", "   ").status_code == 422
    assert say(client, h, cid, "k3", "user", "x" * 20_001).status_code == 422
    assert say(client, h, cid, "bad key!", "user", "x").status_code == 422
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert say(client, h, cid, "k4", "user", "x", timestamp=future).status_code == 422
    assert say(client, h, cid, "k5", "user", "x", metadata={"blob": "y" * 5000}).status_code == 422
    assert client.get(f"/api/v1/conversations/{cid}", headers=h).json()["message_count"] == 0


def test_state_transitions(client):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    url = f"/api/v1/conversations/{cid}/finalize"
    assert client.post(url, json={"status": "in_progress"}, headers=h).status_code == 422
    assert client.post(url, json={"status": "failed", "error_code": "LLM Timeout!"}, headers=h).json()["error_code"] == "llm_timeout_"
    assert client.post(url, json={"status": "failed"}, headers=h).status_code == 200  # repeating is harmless
    conflict = client.post(url, json={"status": "completed"}, headers=h)
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "invalid_state_transition"
    closed = say(client, h, cid, "late", "assistant", "too late")
    assert closed.status_code == 409 and closed.json()["error"]["code"] == "conversation_closed"
    assert say(client, h, cid, "late", "assistant", "too late").status_code == 409  # unknown key on a closed conversation


def test_duplicate_is_still_acknowledged_after_finalize(client):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    say(client, h, cid, "t1:user")
    client.post(f"/api/v1/conversations/{cid}/finalize", json={"status": "completed"}, headers=h)
    assert say(client, h, cid, "t1:user").json()["duplicate"] is True  # a late retry of an already-saved message is not an error


def test_ended_at_never_before_start_and_error_only_on_failed(client):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    done = client.post(f"/api/v1/conversations/{cid}/finalize",
                       json={"status": "completed", "ended_at": "2001-01-01T00:00:00Z", "error_code": "x"}, headers=h).json()
    assert done["duration_seconds"] == 0 and done["error_code"] is None


def test_ownership_isolation(client):
    alice, bob = auth_headers(client), auth_headers(client, "bob@example.com")
    cid = register(client, alice, "shared-session").json()["id"]
    say(client, alice, cid, "k1", "user", "private words")
    base = f"/api/v1/conversations/{cid}"
    for call in (
        lambda: client.get(base, headers=bob), lambda: client.get(base + "/export", headers=bob),
        lambda: say(client, bob, cid, "k2"), lambda: client.post(base + "/finalize", json={"status": "completed"}, headers=bob),
        lambda: client.put(base + "/summary", json={"summary": "x"}, headers=bob), lambda: client.delete(base, headers=bob),
    ):
        assert call().status_code == 404
    assert client.get("/api/v1/conversations", headers=bob).json() == {"items": [], "total": 0, "limit": 20, "offset": 0}
    assert client.get("/api/v1/conversations/stats", headers=bob).json()["total"] == 0
    # Same session id under another account is a different, private conversation
    other = register(client, bob, "shared-session").json()["id"]
    assert other != cid
    assert client.get(base, headers=alice).json()["messages"][0]["content"] == "private words"


def test_list_filters_search_sort_and_pagination(client):
    h = auth_headers(client)
    a1, a2 = make_agent(client, h, "Sales Bot"), make_agent(client, h, "Care Bot")
    now = datetime.now(UTC)
    ids = []
    for i, (agent, status_, secs) in enumerate([(a1, "completed", 30), (a1, "failed", 200), (a2, "completed", 100), (a2, "cancelled", 5)]):
        cid = register(client, h, f"s{i}", agent, started_at=(now - timedelta(hours=10 - i, seconds=0)).isoformat()).json()["id"]
        ids.append(cid)
        client.post(f"/api/v1/conversations/{cid}/finalize", json={"status": status_, "ended_at": (now - timedelta(hours=10 - i) + timedelta(seconds=secs)).isoformat()}, headers=h)
    client.put(f"/api/v1/conversations/{ids[0]}/summary", json={"summary": "Booked", "outcome": "resolved"}, headers=h)
    client.post("/api/v1/conversations", json={"session_id": "live", "agent_id": a1}, headers=h)

    def get(**params):
        return client.get("/api/v1/conversations", params=params, headers=h).json()

    assert get()["total"] == 5 and get()["items"][0]["session_id"] == "live"  # most recent first
    assert [c["session_id"] for c in get(sort="oldest")["items"]][:2] == ["s0", "s1"]
    assert [c["duration_seconds"] for c in get(sort="duration")["items"]][:3] == [200, 100, 30]
    assert get(sort="duration")["items"][-1]["duration_seconds"] is None  # in-progress last
    assert get(agent_id=a2)["total"] == 2
    assert get(status="failed")["total"] == 1 and get(status="in_progress")["total"] == 1
    assert get(outcome="resolved")["total"] == 1 and get(outcome="none")["total"] == 4
    assert get(q="care")["total"] == 2 and get(q="SALES")["total"] == 3
    assert get(q=ids[2][:8])["items"][0]["id"] == ids[2] and get(q="nomatch")["total"] == 0
    assert get(q="100%")["total"] == 0  # wildcard characters are literal
    assert get(date_from=(now - timedelta(hours=8, minutes=30)).isoformat(), date_to=(now - timedelta(hours=7, minutes=30)).isoformat())["total"] == 1
    page = get(limit=2, offset=2)
    assert page["total"] == 5 and len(page["items"]) == 2 and page["limit"] == 2
    assert client.get("/api/v1/conversations", params={"limit": 101}, headers=h).status_code == 422
    assert client.get("/api/v1/conversations", params={"status": "bogus"}, headers=h).status_code == 422


def test_stats(client):
    h = auth_headers(client)
    for i, st in enumerate(["completed", "completed", "failed"]):
        cid = register(client, h, f"s{i}").json()["id"]
        say(client, h, cid, "a")
        client.post(f"/api/v1/conversations/{cid}/finalize", json={"status": st}, headers=h)
    stats = client.get("/api/v1/conversations/stats", headers=h).json()
    assert stats["total"] == 3 and stats["by_status"]["completed"] == 2 and stats["by_status"]["failed"] == 1
    assert stats["total_messages"] == 3 and stats["by_outcome"]["resolved"] == 0


def test_summary_and_outcome_validation(client):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    url = f"/api/v1/conversations/{cid}/summary"
    assert client.put(url, json={"summary": "x", "outcome": "made_up"}, headers=h).status_code == 422
    body = client.put(url, json={"summary": "Caller asked about fees."}, headers=h).json()
    assert body["summary"] == "Caller asked about fees." and body["outcome"] is None  # no outcome is invented


def test_export_txt_and_json(client):
    h = auth_headers(client)
    cid = register(client, h, agent_id=make_agent(client, h)).json()["id"]
    say(client, h, cid, "t1:user", "user", "नमस्ते")
    say(client, h, cid, "t1:assistant", "assistant", "Namaste! Kaise help karoon?")
    txt = client.get(f"/api/v1/conversations/{cid}/export?format=txt", headers=h)
    assert txt.status_code == 200 and "attachment" in txt.headers["content-disposition"] and txt.headers["content-disposition"].endswith('.txt"')
    assert "User: नमस्ते" in txt.text and txt.text.index("User:") < txt.text.index("Assistant:")
    js = client.get(f"/api/v1/conversations/{cid}/export", headers=h).json()
    assert [m["content"] for m in js["messages"]] == ["नमस्ते", "Namaste! Kaise help karoon?"] and js["conversation"]["id"] == cid
    assert "session_id" in js["conversation"] and "recording_ref" not in js["conversation"]


def test_workflow_runs_are_linked_by_session(client, database):
    h = auth_headers(client)
    cid = register(client, h, "wf-session").json()["id"]
    user_id = client.get("/api/v1/users/me", headers=h).json()["id"]
    with next(database.session()) as db:
        db.add(WorkflowExecution(owner_id=uuid.UUID(user_id), workflow_name="send_summary", trigger="call_ended", status="success", session_id="wf-session"))
        db.add(WorkflowExecution(owner_id=uuid.UUID(user_id), workflow_name="other", trigger="call_ended", status="success", session_id="another"))
        db.commit()
    runs = client.get(f"/api/v1/conversations/{cid}", headers=h).json()["workflow_runs"]
    assert [r["workflow_name"] for r in runs] == ["send_summary"]


def test_interrupted_conversations_are_closed_not_completed(client, database):
    h = auth_headers(client)
    cid = register(client, h).json()["id"]
    with next(database.session()) as db:
        row = db.get(Conversation, uuid.UUID(cid))
        row.updated_at = datetime.now(UTC) - timedelta(days=2)
        row.started_at = row.updated_at - timedelta(seconds=60)
        db.commit()
    body = client.get(f"/api/v1/conversations/{cid}", headers=h).json()
    assert body["status"] == "cancelled" and body["error_code"] == "interrupted" and body["duration_seconds"] == 60


def test_message_cap(database):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.conftest import make_settings

    with TestClient(create_app(settings=make_settings(conversations_max_messages=10), database=database)) as small:
        h = auth_headers(small)
        cid = register(small, h).json()["id"]
        for i in range(10):
            assert say(small, h, cid, f"k{i}").status_code == 201
        full = say(small, h, cid, "k10")
        assert full.status_code == 409 and full.json()["error"]["code"] == "conversation_full"
        assert say(small, h, cid, "k3").json()["duplicate"] is True


def test_delete_and_retention(client, database):
    h = auth_headers(client)
    keep, old, gone = (register(client, h, s).json()["id"] for s in ("keep", "old", "gone"))
    for cid in (keep, old):
        say(client, h, cid, "k")
    assert client.delete(f"/api/v1/conversations/{gone}", headers=h).status_code == 204
    assert client.get(f"/api/v1/conversations/{gone}", headers=h).status_code == 404
    with next(database.session()) as db:
        db.get(Conversation, uuid.UUID(old)).started_at = datetime.now(UTC) - timedelta(days=40)
        db.commit()
    assert purge_expired(database, 0) == 0  # disabled
    assert purge_expired(database, 30) == 1
    assert client.get(f"/api/v1/conversations/{old}", headers=h).status_code == 404
    assert client.get(f"/api/v1/conversations/{keep}", headers=h).status_code == 200
    with next(database.session()) as db:
        assert db.scalar(select(ConversationMessage).where(ConversationMessage.conversation_id == uuid.UUID(old))) is None


def test_deleting_the_agent_keeps_the_history(client):
    h = auth_headers(client)
    agent = make_agent(client, h)
    cid = register(client, h, agent_id=agent).json()["id"]
    assert client.delete(f"/api/v1/agents/{agent}", headers=h).status_code in (200, 204)
    body = client.get(f"/api/v1/conversations/{cid}", headers=h).json()
    assert body["agent_name"] == "Support Bot"
