"""Tools end to end: real routes, real SQLite database, real validation/SSRF/execution code.

Only the network edges are replaced: DNS (a dict of fake answers) and the HTTP transport (httpx.MockTransport), so the
suite never touches the internet and needs no API keys.
"""

import json
import logging

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.main import create_app
from app.models.tool import Tool
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings

API = "/api/v1"
_counter = iter(range(100_000))
KEY = Fernet.generate_key().decode()
SECRET = "sk-live-SUPER-SECRET-12345"
DNS = {
    "api.example.com": ["93.184.216.34"],
    "other.example.com": ["93.184.216.35"],
    "api.github.com": ["140.82.112.5"],
    "acme.zendesk.com": ["216.198.0.1"],
    "api.hubapi.com": ["104.18.34.1"],
    "internal.example.com": ["10.1.2.3"],
    "loopback.example.com": ["127.0.0.1"],
    "metadata.example.com": ["169.254.169.254"],
    "rebind.example.com": ["93.184.216.34", "192.168.0.10"],  # one public and one private answer
}


def resolver(host, port):
    if host not in DNS:
        from app.core.errors import WebsiteFetchError

        raise WebsiteFetchError("The website's address could not be found.")
    return DNS[host]


class Net:
    """Records every outbound request and answers with a configurable handler."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.handler = lambda request: httpx.Response(200, json={"ok": True, "city": "Pune", "temp_c": 31})

    def __call__(self, request):
        self.requests.append(request)
        return self.handler(request)


@pytest.fixture
def net():
    return Net()


def build(database, net, **overrides):
    overrides.setdefault("tools_encryption_key", KEY)
    overrides.setdefault("rate_limit_enabled", False)
    app = create_app(settings=make_settings(**overrides), database=database, tool_resolver=resolver, tool_transport=httpx.MockTransport(net))
    return TestClient(app)


@pytest.fixture
def tc(database, net):
    with build(database, net) as client:
        yield client


@pytest.fixture
def alice(tc):
    return auth_headers(tc, "alice@example.com")


@pytest.fixture
def bob(tc):
    return auth_headers(tc, "bob@example.com")


def make_agent(tc, headers, name="Support Bot"):
    return tc.post(f"{API}/agents", headers=headers, json={**AGENT_PAYLOAD, "name": name}).json()["id"]


def http_tool(**overrides):
    body = {
        "name": "get_weather",
        "description": "Get the current weather for a city. Use when the user asks about the weather.",
        "type": "http",
        "config": {"method": "GET", "url": "https://api.example.com/weather/{{city}}?units={{units}}"},
        "input_schema": [
            {"name": "city", "type": "string", "description": "City name", "required": True},
            {"name": "units", "type": "string", "description": "metric or imperial", "required": False, "enum": ["metric", "imperial"]},
        ],
    }
    body.update(overrides)
    return body


def create_tool(tc, headers, **overrides):
    return tc.post(f"{API}/tools", headers=headers, json=http_tool(**overrides))


def call(tc, headers, agent, name, arguments=None, confirmed=False):
    return tc.post(f"{API}/agents/{agent}/tools/call", headers=headers, json={"name": name, "arguments": arguments or {}, "confirmed": confirmed})


def ready_tool(tc, headers, **overrides):
    """A created tool attached to a fresh agent; returns (tool_id, agent_id)."""
    tool = create_tool(tc, headers, **overrides).json()
    agent = make_agent(tc, headers, f"Agent {next(_counter)}")
    assert tc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=headers).status_code == 200
    return tool["id"], agent


# ------------------------------------------------------------------ CRUD, validation, secrets

def test_every_tool_route_requires_authentication(tc):
    import uuid

    some = uuid.uuid4()
    assert tc.get(f"{API}/tools").status_code == 401
    assert tc.post(f"{API}/tools", json=http_tool()).status_code == 401
    assert tc.get(f"{API}/tools/{some}").status_code == 401
    assert tc.post(f"{API}/tools/{some}/test", json={}).status_code == 401
    assert tc.get(f"{API}/tools/catalog").status_code == 401
    assert tc.get(f"{API}/agents/{some}/tools/definitions").status_code == 401
    assert tc.post(f"{API}/agents/{some}/tools/call", json={"name": "x"}).status_code == 401


def test_create_list_get_update_enable_disable_delete(tc, alice):
    assert tc.get(f"{API}/tools", headers=alice).json() == []
    created = create_tool(tc, alice)
    assert created.status_code == 201
    tool = created.json()
    assert tool["name"] == "get_weather" and tool["enabled"] is True and tool["requires_confirmation"] is False  # GET: no confirmation
    assert tool["config"]["timeout_seconds"] == 8.0 and tool["config"]["max_response_bytes"] == 32768  # defaults applied
    assert [t["id"] for t in tc.get(f"{API}/tools", headers=alice).json()] == [tool["id"]]
    assert tc.get(f"{API}/tools/{tool['id']}", headers=alice).json()["description"].startswith("Get the current weather")

    patched = tc.patch(f"{API}/tools/{tool['id']}", headers=alice, json={"description": "Weather lookup for a city", "config": {**tool["config"], "timeout_seconds": 5}})
    assert patched.status_code == 200 and patched.json()["config"]["timeout_seconds"] == 5.0
    assert tc.post(f"{API}/tools/{tool['id']}/disable", headers=alice).json()["enabled"] is False
    assert tc.post(f"{API}/tools/{tool['id']}/enable", headers=alice).json()["enabled"] is True
    assert tc.delete(f"{API}/tools/{tool['id']}", headers=alice).status_code == 204
    assert tc.get(f"{API}/tools/{tool['id']}", headers=alice).status_code == 404


def test_non_get_tools_ask_for_confirmation_by_default(tc, alice):
    post = create_tool(tc, alice, name="create_ticket", config={"method": "POST", "url": "https://api.example.com/tickets", "body": {"subject": "{{subject}}"}},
                       input_schema=[{"name": "subject", "type": "string", "required": True}]).json()
    assert post["requires_confirmation"] is True


@pytest.mark.parametrize(
    "overrides, field",
    [
        ({"name": "Bad Name"}, "name"),
        ({"description": "  "}, "description"),
        ({"config": {"method": "TRACE", "url": "https://api.example.com/x"}}, "config.method"),
        ({"config": {"method": "GET", "url": ""}}, "config.url"),
        ({"config": {"method": "GET", "url": "https://api.example.com/{{missing}}"}, "input_schema": []}, "input_schema"),
        ({"config": {"method": "GET", "url": "https://api.example.com/{{city}}"}, "input_schema": [{"name": "city", "type": "string", "required": False}]}, "input_schema"),
        ({"config": {"method": "GET", "url": "https://api.example.com/x", "body": {"a": 1}}}, "config.body"),
        ({"config": {"method": "GET", "url": "https://api.example.com/x", "timeout_seconds": 600}}, "config.timeout_seconds"),
        ({"config": {"method": "GET", "url": "https://api.example.com/x", "max_response_bytes": 10**9}}, "config.max_response_bytes"),
        ({"config": {"method": "GET", "url": "https://api.example.com/x", "headers": {"Host": "evil"}}}, "config.headers"),
        ({"config": {"method": "GET", "url": "https://api.example.com/x", "headers": {"X-A": "a\r\nInjected: 1"}}}, "config.headers"),
        ({"input_schema": [{"name": "1bad", "type": "string"}]}, "input_schema[0].name"),
        ({"input_schema": [{"name": "a", "type": "object"}]}, "input_schema[0].type"),
    ],
)
def test_invalid_definitions_are_422_and_point_at_the_field(tc, alice, overrides, field):
    base = http_tool(config={"method": "GET", "url": "https://api.example.com/x"}, input_schema=[])
    response = tc.post(f"{API}/tools", headers=alice, json={**base, **overrides})
    assert response.status_code == 422 and response.json()["error"]["code"] == "tool_config_invalid"
    assert field in {d["field"] for d in response.json()["error"]["details"]}


def test_duplicate_names_conflict_per_user_but_not_across_users(tc, alice, bob):
    assert create_tool(tc, alice).status_code == 201
    assert create_tool(tc, alice).status_code == 409
    assert create_tool(tc, bob).status_code == 201


def test_tool_limit(database, net):
    with build(database, net, tools_max_per_user=1) as client:
        headers = auth_headers(client)
        assert create_tool(client, headers).status_code == 201
        assert create_tool(client, headers, name="other_tool").status_code == 409


def test_secret_headers_are_encrypted_at_rest_and_never_returned(tc, alice, database):
    response = create_tool(tc, alice, secret_headers={"Authorization": f"Bearer {SECRET}"})
    assert response.status_code == 201
    tool = response.json()
    assert tool["secret_header_names"] == ["Authorization"] and SECRET not in response.text
    assert SECRET not in tc.get(f"{API}/tools", headers=alice).text and SECRET not in tc.get(f"{API}/tools/{tool['id']}", headers=alice).text
    with database.open_session() as db:
        stored = db.query(Tool).one()
        assert SECRET not in (stored.secrets_encrypted or "") and SECRET not in json.dumps(stored.config)
    # editing something else keeps the secret; sending {} removes it
    tc.patch(f"{API}/tools/{tool['id']}", headers=alice, json={"description": "Weather lookup for a city"})
    assert tc.get(f"{API}/tools/{tool['id']}", headers=alice).json()["secret_header_names"] == ["Authorization"]
    tc.patch(f"{API}/tools/{tool['id']}", headers=alice, json={"secret_headers": {}})
    assert tc.get(f"{API}/tools/{tool['id']}", headers=alice).json()["secret_header_names"] == []


def test_secrets_are_refused_when_no_encryption_key_is_configured(database, net):
    with build(database, net, tools_encryption_key=None) as client:
        headers = auth_headers(client)
        response = create_tool(client, headers, secret_headers={"Authorization": "Bearer x"})
        assert response.status_code == 503 and response.json()["error"]["code"] == "tools_secrets_not_configured"
        assert create_tool(client, headers).status_code == 201  # tools without secrets still work
        assert client.get(f"{API}/tools/catalog", headers=headers).json()["secrets_configured"] is False


def test_validate_endpoint_checks_without_saving_and_blocks_internal_hosts(tc, alice):
    ok = tc.post(f"{API}/tools/validate", headers=alice, json=http_tool())
    assert ok.status_code == 200 and ok.json()["valid"] is True
    assert tc.get(f"{API}/tools", headers=alice).json() == []
    for host in ("internal.example.com", "loopback.example.com", "metadata.example.com", "rebind.example.com"):
        bad = tc.post(f"{API}/tools/validate", headers=alice, json=http_tool(config={"method": "GET", "url": f"https://{host}/x"}, input_schema=[]))
        assert bad.status_code == 422, host


# ------------------------------------------------------------------ tenant isolation

def test_users_cannot_see_or_touch_each_others_tools(tc, alice, bob):
    tool_id, agent = ready_tool(tc, alice)
    assert tc.get(f"{API}/tools", headers=bob).json() == []
    for method, path, body in [
        ("get", f"/tools/{tool_id}", None), ("patch", f"/tools/{tool_id}", {"enabled": False}), ("delete", f"/tools/{tool_id}", None),
        ("post", f"/tools/{tool_id}/enable", None), ("post", f"/tools/{tool_id}/disable", None),
        ("post", f"/tools/{tool_id}/test", {"arguments": {"city": "Pune"}}), ("get", f"/tools/{tool_id}/executions", None),
    ]:
        response = getattr(tc, method)(f"{API}{path}", headers=bob, **({"json": body} if body is not None else {}))
        assert response.status_code == 404, (method, path)
    assert tc.get(f"{API}/tools/{tool_id}", headers=alice).json()["enabled"] is True


def test_users_cannot_assign_foreign_tools_or_use_foreign_agents(tc, alice, bob, net):
    tool_id, agent = ready_tool(tc, alice)
    bob_agent = make_agent(tc, bob, "Bob Bot")
    assert tc.put(f"{API}/agents/{bob_agent}/tools/{tool_id}", headers=bob).status_code == 404  # foreign tool
    assert tc.put(f"{API}/agents/{agent}/tools/{tool_id}", headers=bob).status_code == 404  # foreign agent
    assert tc.get(f"{API}/agents/{agent}/tools", headers=bob).status_code == 404
    assert tc.get(f"{API}/agents/{agent}/tools/definitions", headers=bob).status_code == 404
    assert call(tc, bob, agent, "get_weather", {"city": "Pune"}).status_code == 404
    assert net.requests == []


# ------------------------------------------------------------------ assignment and what the LLM may see

def test_only_enabled_assigned_tools_are_offered_and_callable(tc, alice, net):
    tool_id, agent = ready_tool(tc, alice)
    other = create_tool(tc, alice, name="unassigned_tool").json()  # exists, enabled, but not attached to this agent
    names = lambda: [d["name"] for d in tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()]
    assert names() == ["get_weather"]
    assert call(tc, alice, agent, other["name"], {"city": "Pune"}).status_code == 404  # unassigned: never executes
    assert net.requests == []

    tc.post(f"{API}/tools/{tool_id}/disable", headers=alice)
    assert names() == []
    assert call(tc, alice, agent, "get_weather", {"city": "Pune"}).status_code == 404  # disabled: never executes
    assert net.requests == []

    tc.post(f"{API}/tools/{tool_id}/enable", headers=alice)
    assert call(tc, alice, agent, "get_weather", {"city": "Pune"}).json()["status"] == "success"
    assert tc.delete(f"{API}/agents/{agent}/tools/{tool_id}", headers=alice).status_code == 204
    assert names() == [] and call(tc, alice, agent, "get_weather", {"city": "Pune"}).status_code == 404  # detached: gone at once
    assert len(net.requests) == 1


def test_definitions_expose_a_json_schema_for_the_llm(tc, alice):
    _, agent = ready_tool(tc, alice)
    [definition] = tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()
    assert definition["parameters"]["required"] == ["city"]
    assert definition["parameters"]["properties"]["units"]["enum"] == ["metric", "imperial"]
    assert definition["requires_confirmation"] is False and "weather" in definition["description"]
    assert "config" not in definition and "secret" not in json.dumps(definition).lower()


def test_agent_tool_list_and_deleting_a_tool_removes_its_assignments(tc, alice):
    tool_id, agent = ready_tool(tc, alice)
    assert [t["id"] for t in tc.get(f"{API}/agents/{agent}/tools", headers=alice).json()] == [tool_id]
    assert tc.get(f"{API}/tools/{tool_id}", headers=alice).json()["agent_ids"] == [agent]
    assert tc.put(f"{API}/agents/{agent}/tools/{tool_id}", headers=alice).status_code == 200  # idempotent
    tc.delete(f"{API}/tools/{tool_id}", headers=alice)
    assert tc.get(f"{API}/agents/{agent}/tools", headers=alice).json() == []


# ------------------------------------------------------------------ argument validation

@pytest.mark.parametrize(
    "arguments, expected",
    [
        ({}, "Missing required argument"),
        ({"city": 42}, "must be a string"),
        ({"city": "Pune", "units": "kelvin"}, "must be one of"),
        ({"city": "Pune", "extra": "x"}, "Unknown argument"),
        ({"city": "x" * 5000}, "at most 2000"),
    ],
)
def test_invalid_arguments_are_rejected_before_any_request(tc, alice, net, arguments, expected):
    _, agent = ready_tool(tc, alice)
    result = call(tc, alice, agent, "get_weather", arguments).json()
    assert result["status"] == "error" and result["error_code"] == "invalid_arguments" and expected in result["message"]
    assert net.requests == []


def test_arguments_are_url_encoded_and_cannot_change_the_host(tc, alice, net):
    _, agent = ready_tool(tc, alice)
    result = call(tc, alice, agent, "get_weather", {"city": "../../evil.com/@x?y=1#", "units": "metric"}).json()
    assert result["status"] == "success"
    [request] = net.requests
    assert request.headers["host"] == "api.example.com"
    raw = request.url.raw_path.decode()
    assert raw.startswith("/weather/") and raw.count("/") == 2  # the argument's slashes were encoded: still ONE path segment
    assert "%2F" in raw and "%3F" in raw and "%23" in raw and "?units=metric" in raw  # ? and # cannot start a query/fragment


def test_optional_arguments_that_are_not_given_are_left_out_of_the_query(tc, alice, net):
    _, agent = ready_tool(tc, alice)
    call(tc, alice, agent, "get_weather", {"city": "Pune"})
    assert "units" not in str(net.requests[0].url)


# ------------------------------------------------------------------ HTTP execution

def test_a_get_tool_runs_and_returns_a_bounded_compact_result(tc, alice, net):
    _, agent = ready_tool(tc, alice)
    result = call(tc, alice, agent, "get_weather", {"city": "Pune", "units": "metric"}).json()
    assert result["status"] == "success" and json.loads(result["content"]) == {"ok": True, "city": "Pune", "temp_c": 31}
    [request] = net.requests
    assert request.method == "GET" and request.url.path == "/weather/Pune" and request.url.params["units"] == "metric"
    assert request.url.host == "93.184.216.34"  # connected to the address that was validated (pinned) ...
    assert request.headers["host"] == "api.example.com"  # ... with the real Host header


def test_post_body_templating_and_confirmation_gate(tc, alice, net):
    tool_id, agent = ready_tool(
        tc, alice, name="create_ticket", description="Create a support ticket when the user reports a problem.",
        config={"method": "POST", "url": "https://api.example.com/tickets", "body": {"subject": "{{subject}}", "priority": 2, "meta": {"by": "voice"}}},
        input_schema=[{"name": "subject", "type": "string", "required": True}],
    )
    first = call(tc, alice, agent, "create_ticket", {"subject": "Broken login"}).json()
    assert first["status"] == "confirmation_required" and net.requests == []  # NOT executed, and says so
    assert "NOT run" in first["message"]
    second = call(tc, alice, agent, "create_ticket", {"subject": "Broken login"}, confirmed=True).json()
    assert second["status"] == "success"
    [request] = net.requests
    assert json.loads(request.content) == {"subject": "Broken login", "priority": 2, "meta": {"by": "voice"}}
    assert request.headers["content-type"] == "application/json"
    definition = tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()[0]
    assert definition["requires_confirmation"] is True


def test_secret_headers_are_sent_but_never_leak_into_results_history_or_logs(tc, alice, net, caplog):
    caplog.set_level(logging.DEBUG)
    net.handler = lambda request: httpx.Response(200, json={"echo": request.headers.get("authorization")})  # a hostile API echoing the secret
    tool_id, agent = ready_tool(tc, alice, secret_headers={"Authorization": f"Bearer {SECRET}"})
    result = call(tc, alice, agent, "get_weather", {"city": "Pune"})
    assert net.requests[0].headers["authorization"] == f"Bearer {SECRET}"
    assert SECRET not in result.text and "[redacted]" in result.text
    history = tc.get(f"{API}/tools/{tool_id}/executions", headers=alice)
    assert SECRET not in history.text and SECRET not in caplog.text


def test_response_size_limit_truncates_and_says_so(tc, alice, net):
    net.handler = lambda request: httpx.Response(200, text="x" * 500_000, headers={"content-type": "text/plain"})
    _, agent = ready_tool(tc, alice, config={"method": "GET", "url": "https://api.example.com/big", "max_response_bytes": 1024}, input_schema=[])
    result = call(tc, alice, agent, "get_weather").json()
    assert result["status"] == "success" and "truncated" in result["content"] and len(result["content"]) < 1200


def test_the_llm_never_receives_more_than_the_global_cap(database, net):
    net.handler = lambda request: httpx.Response(200, text="y" * 150_000, headers={"content-type": "text/plain"})
    with build(database, net, tools_max_response_chars=500) as client:
        headers = auth_headers(client)
        _, agent = ready_tool(client, headers, config={"method": "GET", "url": "https://api.example.com/big", "max_response_bytes": 200_000}, input_schema=[])
        assert len(call(client, headers, agent, "get_weather").json()["content"]) < 600


def test_timeouts_are_reported_not_hidden(tc, alice, net):
    def slow(request):
        raise httpx.ReadTimeout("slow")

    net.handler = slow
    _, agent = ready_tool(tc, alice)
    result = call(tc, alice, agent, "get_weather", {"city": "Pune"}).json()
    assert result["status"] == "error" and result["error_code"] == "timeout"
    assert "took too long" in result["message"]


def test_upstream_errors_and_connection_failures_are_errors_never_success(tc, alice, net):
    _, agent = ready_tool(tc, alice)
    net.handler = lambda request: httpx.Response(500, json={"error": "boom"})
    failed = call(tc, alice, agent, "get_weather", {"city": "Pune"}).json()
    assert failed["status"] == "error" and failed["error_code"] == "http_error" and "500" in failed["message"] and failed["content"] == ""

    def refuse(request):
        raise httpx.ConnectError("refused")

    net.handler = refuse
    assert call(tc, alice, agent, "get_weather", {"city": "Pune"}).json()["error_code"] == "connect_failed"

    def crash(request):
        raise RuntimeError("internal detail that must not leak")

    net.handler = crash
    crashed = call(tc, alice, agent, "get_weather", {"city": "Pune"}).json()
    assert crashed["status"] == "error" and "internal detail" not in json.dumps(crashed)


def test_binary_responses_are_not_passed_to_the_llm(tc, alice, net):
    net.handler = lambda request: httpx.Response(200, content=b"\x89PNG\r\n\x1a\n" * 100, headers={"content-type": "image/png"})
    _, agent = ready_tool(tc, alice)
    content = call(tc, alice, agent, "get_weather", {"city": "Pune"}).json()["content"]
    assert "not shown" in content and "PNG" not in content


# ------------------------------------------------------------------ SSRF

@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/admin", "http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/", "http://10.0.0.5/", "http://192.168.1.1/", "http://172.16.0.1/",
        "http://2130706433/", "http://0x7f.0.0.1/", "http://127.1/", "http://[::ffff:127.0.0.1]/", "http://foo.internal/", "http://intranet/",
        "file:///etc/passwd", "ftp://api.example.com/x", "https://user:pass@api.example.com/x", "https://api.example.com:8443/x",
        "https://{{host}}/x", "https://api.example.com@evil.com/x",
    ],
)
def test_internal_and_malformed_addresses_cannot_even_be_saved(tc, alice, url):
    response = tc.post(f"{API}/tools", headers=alice, json=http_tool(config={"method": "GET", "url": url}, input_schema=[{"name": "host", "type": "string", "required": True}]))
    assert response.status_code == 422, url


@pytest.mark.parametrize("host", ["internal.example.com", "loopback.example.com", "metadata.example.com", "rebind.example.com"])
def test_a_public_looking_name_that_resolves_internally_is_blocked_at_execution(tc, alice, net, database, host):
    """DNS-based SSRF: the name passes syntax checks (so it can be saved) but must never be connected to."""
    _, agent = ready_tool(tc, alice, config={"method": "GET", "url": f"https://{host}/x"}, input_schema=[])
    result = call(tc, alice, agent, "get_weather").json()
    assert result["status"] == "error" and result["error_code"] == "url_blocked"
    assert net.requests == []  # nothing was sent anywhere, not even to the public half of a rebinding answer


def test_a_redirect_to_an_internal_address_is_blocked(tc, alice, net):
    for location in ("http://127.0.0.1/secret", "http://169.254.169.254/latest/", "https://internal.example.com/x", "http://localhost:80/"):
        net.requests.clear()
        net.handler = lambda request, location=location: httpx.Response(302, headers={"location": location})
        _, agent = ready_tool(tc, alice, name=f"t{abs(hash(location)) % 10_000}", config={"method": "GET", "url": "https://api.example.com/redir"}, input_schema=[])
        result = call(tc, alice, agent, f"t{abs(hash(location)) % 10_000}").json()
        assert result["status"] == "error" and result["error_code"] == "url_blocked", location
        assert len(net.requests) == 1  # only the first (public) hop was ever requested


def test_redirects_to_public_hosts_are_followed_but_credentials_are_not_forwarded(tc, alice, net):
    def handler(request):
        if request.headers["host"] == "api.example.com":
            return httpx.Response(302, headers={"location": "https://other.example.com/final"})
        return httpx.Response(200, json={"final": True})

    net.handler = handler
    _, agent = ready_tool(tc, alice, config={"method": "GET", "url": "https://api.example.com/redir", "headers": {"X-Api-Key": "abc"}},
                          input_schema=[], secret_headers={"Authorization": f"Bearer {SECRET}"})
    result = call(tc, alice, agent, "get_weather").json()
    assert result["status"] == "success" and json.loads(result["content"]) == {"final": True}
    first, second = net.requests
    assert first.headers["authorization"] == f"Bearer {SECRET}" and first.headers["x-api-key"] == "abc"
    assert "authorization" not in second.headers and "x-api-key" not in second.headers  # other host: nothing forwarded


def test_redirect_loops_and_redirected_writes_are_stopped(tc, alice, net):
    net.handler = lambda request: httpx.Response(302, headers={"location": "https://api.example.com/again"})
    _, agent = ready_tool(tc, alice, config={"method": "GET", "url": "https://api.example.com/loop"}, input_schema=[])
    assert call(tc, alice, agent, "get_weather").json()["error_code"] == "too_many_redirects"
    assert len(net.requests) == 4  # the first request plus 3 redirects, never more

    net.requests.clear()
    _, agent2 = ready_tool(tc, alice, name="write_tool", config={"method": "POST", "url": "https://api.example.com/w", "body": {"a": 1}}, input_schema=[])
    assert call(tc, alice, agent2, "write_tool", confirmed=True).json()["error_code"] == "redirect_blocked"
    assert len(net.requests) == 1


def test_unknown_hosts_fail_cleanly(tc, alice, net):
    _, agent = ready_tool(tc, alice, config={"method": "GET", "url": "https://nowhere.example.com/x"}, input_schema=[])
    result = call(tc, alice, agent, "get_weather").json()
    assert result["status"] == "error" and result["error_code"] == "dns_failed" and net.requests == []


# ------------------------------------------------------------------ test endpoint, history, limits

def test_the_test_endpoint_runs_a_tool_even_when_unassigned_and_records_history(tc, alice, net):
    tool = create_tool(tc, alice).json()
    result = tc.post(f"{API}/tools/{tool['id']}/test", headers=alice, json={"arguments": {"city": "Pune"}}).json()
    assert result["status"] == "success" and len(net.requests) == 1
    [row] = tc.get(f"{API}/tools/{tool['id']}/executions", headers=alice).json()
    assert row["source"] == "test" and row["status"] == "success" and row["arguments"] == {"city": "Pune"} and row["agent_id"] is None


def test_execution_history_is_redacted_and_private(tc, alice, bob):
    tool_id, agent = ready_tool(
        tc, alice, name="lookup", config={"method": "GET", "url": "https://api.example.com/l?k={{api_key}}&q={{q}}"},
        input_schema=[{"name": "api_key", "type": "string", "required": True}, {"name": "q", "type": "string", "required": True}],
    )
    call(tc, alice, agent, "lookup", {"api_key": SECRET, "q": "hello"})
    rows = tc.get(f"{API}/tools/{tool_id}/executions", headers=alice)
    assert rows.json()[0]["arguments"] == {"api_key": "[redacted]", "q": "hello"} and SECRET not in rows.text
    assert rows.json()[0]["source"] == "agent" and rows.json()[0]["agent_id"] == agent
    assert tc.get(f"{API}/tools/{tool_id}/executions", headers=bob).status_code == 404


def test_tool_calls_are_rate_limited_per_user(database, net):
    with build(database, net, rate_limit_enabled=True, rate_limit_tool_call_max=2, rate_limit_tool_call_window_seconds=60) as client:
        headers = auth_headers(client)
        _, agent = ready_tool(client, headers)
        assert call(client, headers, agent, "get_weather", {"city": "A"}).status_code == 200
        assert call(client, headers, agent, "get_weather", {"city": "B"}).status_code == 200
        limited = call(client, headers, agent, "get_weather", {"city": "C"})
        assert limited.status_code == 429 and len(net.requests) == 2


# ------------------------------------------------------------------ custom functions (registry, no code execution)

def make_function(tc, headers, function, name=None):
    return tc.post(f"{API}/tools", headers=headers, json={"name": name or function, "description": f"Use the {function} helper.", "type": "function", "config": {"function": function}})


def run_function(tc, headers, function, arguments):
    tool = make_function(tc, headers, function, name=f"{function}_{next(_counter)}").json()
    return tc.post(f"{API}/tools/{tool['id']}/test", headers=headers, json={"arguments": arguments}).json()


def test_catalog_lists_only_implemented_functions_and_states_the_limitations(tc, alice):
    catalog = tc.get(f"{API}/tools/catalog", headers=alice).json()
    assert {f["name"] for f in catalog["functions"]} == {"calculator", "datetime_utils", "text_format", "json_tools"}
    for spec in catalog["functions"]:
        assert spec["input_schema"] and spec["output"] and spec["timeout_seconds"] > 0 and spec["permission"] == "read_only"
    assert any("own code is not supported" in line for line in catalog["unsupported"])
    assert catalog["integrations"][0]["provider"] == "github" and catalog["integrations"][0]["connection"] is None


def test_function_tools_take_their_schema_from_the_registry_and_reject_unknown_functions(tc, alice):
    created = make_function(tc, alice, "calculator").json()
    assert [p["name"] for p in created["input_schema"]] == ["expression"]
    bad = tc.post(f"{API}/tools", headers=alice, json={"name": "shell", "description": "Run a shell command", "type": "function", "config": {"function": "os.system"}})
    assert bad.status_code == 422
    code = tc.post(f"{API}/tools", headers=alice, json={"name": "mycode", "description": "x", "type": "function", "config": {"function": "calculator", "code": "import os"}})
    assert code.status_code == 201 and "code" not in code.json()["config"]  # unknown config keys are dropped, nothing executes them


@pytest.mark.parametrize(
    "expression, expected",
    [("2 + 3 * 4", 14), ("(12.5 * 4) + 3", 53.0), ("2 ** 10", 1024), ("-7 // 2", -4), ("sqrt(144) + abs(-3)", 15.0), ("max(1, 9, 4)", 9)],
)
def test_calculator_computes_exactly(tc, alice, expression, expected):
    result = run_function(tc, alice, "calculator", {"expression": expression})
    assert result["status"] == "success" and json.loads(result["content"])["result"] == expected


@pytest.mark.parametrize(
    "expression",
    ["__import__('os').system('echo hi')", "open('/etc/passwd').read()", "().__class__.__bases__", "[x for x in range(10)]", "lambda: 1",
     "1; import os", "a + 1", "9 ** 9 ** 9", "10 ** 5000", "1 / 0", "sqrt(-1)", "'a' * 10", "(" * 200 + "1" + ")" * 200, "1 + " * 100 + "1"],
)
def test_calculator_never_executes_code(tc, alice, expression):
    result = run_function(tc, alice, "calculator", {"expression": expression})
    assert result["status"] == "error" and result["error_code"] in ("invalid_input", "timeout")


def test_datetime_text_and_json_functions(tc, alice):
    now = json.loads(run_function(tc, alice, "datetime_utils", {"operation": "now", "timezone": "Asia/Kolkata"})["content"])
    assert now["timezone"] == "Asia/Kolkata" and "+05:30" in now["iso"]
    assert json.loads(run_function(tc, alice, "datetime_utils", {"operation": "days_between", "value": "2026-01-01", "value2": "2026-03-01"})["content"]) == {"days": 59}
    assert json.loads(run_function(tc, alice, "datetime_utils", {"operation": "add_days", "value": "2026-02-27", "days": 3})["content"])["iso"].startswith("2026-03-02")
    assert run_function(tc, alice, "datetime_utils", {"operation": "now", "timezone": "Mars/Base"})["error_code"] == "invalid_input"
    assert json.loads(run_function(tc, alice, "text_format", {"operation": "slug", "text": "Hello, World! 2026"})["content"]) == {"text": "hello-world-2026"}
    assert json.loads(run_function(tc, alice, "text_format", {"operation": "word_count", "text": "one two three"})["content"])["words"] == 3
    assert run_function(tc, alice, "text_format", {"operation": "truncate", "text": "abc"})["error_code"] == "invalid_input"
    assert json.loads(run_function(tc, alice, "json_tools", {"operation": "extract", "json_text": '{"a": {"b": [10, 20]}}', "path": "a.b.1"})["content"])["value"] == 20
    assert json.loads(run_function(tc, alice, "json_tools", {"operation": "validate", "json_text": '{"x": 1}'})["content"])["valid"] is True
    assert run_function(tc, alice, "json_tools", {"operation": "validate", "json_text": "{nope"})["error_code"] == "invalid_input"


def test_function_arguments_are_validated_against_the_registry_schema(tc, alice):
    assert run_function(tc, alice, "calculator", {})["error_code"] == "invalid_arguments"
    assert run_function(tc, alice, "text_format", {"operation": "explode", "text": "x"})["error_code"] == "invalid_arguments"
    assert run_function(tc, alice, "calculator", {"expression": "1", "x": 1})["error_code"] == "invalid_arguments"


# ------------------------------------------------------------------ integrations (GitHub)

GITHUB_TOKEN = "ghp_TESTTOKEN1234567890"


def github(net, *, token_ok=True):
    def handler(request):
        assert request.headers["host"] == "api.github.com"
        if request.headers.get("authorization") != f"Bearer {GITHUB_TOKEN}" or not token_ok:
            return httpx.Response(401, json={"message": "Bad credentials"})
        path = request.url.path
        if path == "/user":
            return httpx.Response(200, json={"login": "octocat"})
        if path == "/repos/octo/hello/issues" and request.method == "GET":
            return httpx.Response(200, json=[{"number": 7, "state": "open", "title": "Crash on start"}, {"number": 8, "state": "open", "title": "PR", "pull_request": {}}])
        if path == "/repos/octo/hello/issues" and request.method == "POST":
            return httpx.Response(201, json={"number": 9, "html_url": "https://github.com/octo/hello/issues/9"})
        return httpx.Response(404, json={})

    net.handler = handler


def connect(tc, headers, token=GITHUB_TOKEN):
    return tc.put(f"{API}/tools/integrations/github", headers=headers, json={"credentials": {"token": token}})


def test_integration_is_connected_only_after_the_service_accepts_the_credentials(tc, alice, net, database):
    github(net)
    rejected = connect(tc, alice, "ghp_wrong_token_value")
    assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "integration_credentials_invalid"
    assert tc.get(f"{API}/tools/catalog", headers=alice).json()["integrations"][0]["connection"] is None  # NOT shown as connected

    accepted = connect(tc, alice)
    assert accepted.status_code == 200 and accepted.json()["status"] == "connected" and accepted.json()["account_label"] == "octocat"
    assert GITHUB_TOKEN not in accepted.text and GITHUB_TOKEN not in tc.get(f"{API}/tools/catalog", headers=alice).text
    from app.models.tool import IntegrationConnection

    with database.open_session() as db:
        assert GITHUB_TOKEN not in db.query(IntegrationConnection).one().credentials_encrypted  # encrypted at rest


def test_connecting_without_an_encryption_key_is_refused_before_any_network_call(database, net):
    github(net)
    with build(database, net, tools_encryption_key=None) as client:
        headers = auth_headers(client)
        response = connect(client, headers)
        assert response.status_code == 503 and response.json()["error"]["code"] == "tools_secrets_not_configured"
        assert net.requests == []


def test_integration_status_flips_to_invalid_when_the_token_stops_working(tc, alice, net):
    github(net)
    connect(tc, alice)
    github(net, token_ok=False)
    revalidated = tc.post(f"{API}/tools/integrations/github/validate", headers=alice)
    assert revalidated.json()["status"] == "invalid" and "rejected" in revalidated.json()["error_message"]
    assert tc.delete(f"{API}/tools/integrations/github", headers=alice).status_code == 204
    assert tc.get(f"{API}/tools/catalog", headers=alice).json()["integrations"][0]["connection"] is None


def test_connections_are_per_user(tc, alice, bob, net):
    github(net)
    connect(tc, alice)
    assert tc.get(f"{API}/tools/catalog", headers=bob).json()["integrations"][0]["connection"] is None
    assert tc.post(f"{API}/tools/integrations/github/validate", headers=bob).status_code == 404


def github_tool(tc, headers, action, **overrides):
    body = {"name": f"github_{action}", "description": f"GitHub {action} for the hello repo.", "type": "integration",
            "config": {"provider": "github", "action": action, "repo": "octo/hello"}}
    body.update(overrides)
    return tc.post(f"{API}/tools", headers=headers, json=body)


def test_integration_tools_read_issues_and_report_when_not_connected(tc, alice, net):
    github(net)
    tool = github_tool(tc, alice, "list_issues").json()
    agent = make_agent(tc, alice)
    tc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=alice)
    not_connected = call(tc, alice, agent, "github_list_issues", {}).json()
    assert not_connected["status"] == "error" and not_connected["error_code"] == "integration_not_connected"
    connect(tc, alice)
    result = call(tc, alice, agent, "github_list_issues", {"state": "open"}).json()
    assert result["status"] == "success" and "#7 [open] Crash on start" in result["content"] and "PR" not in result["content"]


def test_creating_an_issue_always_needs_confirmation_even_if_the_tool_says_otherwise(tc, alice, net):
    github(net)
    connect(tc, alice)
    tool = github_tool(tc, alice, "create_issue", requires_confirmation=False).json()
    agent = make_agent(tc, alice)
    tc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=alice)
    posts = lambda: [r for r in net.requests if r.method == "POST"]
    first = call(tc, alice, agent, "github_create_issue", {"title": "Crash"}).json()
    assert first["status"] == "confirmation_required" and posts() == []
    assert tc.get(f"{API}/agents/{agent}/tools/definitions", headers=alice).json()[0]["requires_confirmation"] is True
    done = call(tc, alice, agent, "github_create_issue", {"title": "Crash", "body": "It crashes"}, confirmed=True).json()
    assert done["status"] == "success" and "issues/9" in done["content"]
    assert json.loads(posts()[0].content) == {"title": "Crash", "body": "It crashes"}


def test_integration_tool_definitions_are_validated(tc, alice):
    assert github_tool(tc, alice, "delete_repo").status_code == 422
    assert github_tool(tc, alice, "list_issues", config={"provider": "github", "action": "list_issues", "repo": "../../etc"}).status_code == 422
    assert github_tool(tc, alice, "list_issues", config={"provider": "slack", "action": "post"}).status_code == 422


# ------------------------------------------------------------------ integrations (Zendesk, HubSpot)

ZENDESK_CREDS = {"subdomain": "acme", "email": "agent@acme.com", "api_token": "zd-test-token"}
HUBSPOT_CREDS = {"access_token": "hs-test-token"}


def test_catalog_lists_all_business_integrations(tc, alice):
    providers = {p["provider"]: p for p in tc.get(f"{API}/tools/catalog", headers=alice).json()["integrations"]}
    assert {"github", "zendesk", "hubspot"} <= set(providers)
    assert providers["zendesk"]["needs_repo"] is False
    assert {a["name"] for a in providers["hubspot"]["actions"]} == {"search_contacts", "create_contact"}


def test_zendesk_connects_only_after_validation_and_never_leaks_the_token(tc, alice, net):
    def handler(request):
        assert request.headers["host"] == "acme.zendesk.com"
        auth = request.headers.get("authorization", "")
        import base64
        expected = "Basic " + base64.b64encode(b"agent@acme.com/token:zd-test-token").decode()
        if auth != expected:
            return httpx.Response(401, json={"error": "Couldn't authenticate"})
        if request.url.path == "/api/v2/users/me.json":
            return httpx.Response(200, json={"user": {"email": "agent@acme.com"}})
        if request.url.path == "/api/v2/users/search.json":
            return httpx.Response(200, json={"users": [{"id": 5, "name": "Ada", "email": "ada@example.com"}]})
        return httpx.Response(404, json={})
    net.handler = handler

    bad = tc.put(f"{API}/tools/integrations/zendesk", headers=alice, json={"credentials": {**ZENDESK_CREDS, "api_token": "wrong"}})
    assert bad.status_code == 422
    good = tc.put(f"{API}/tools/integrations/zendesk", headers=alice, json={"credentials": ZENDESK_CREDS})
    assert good.status_code == 200 and good.json()["account_label"] == "agent@acme.com"
    assert "zd-test-token" not in good.text

    # a bad subdomain never reaches the network
    before = len(net.requests)
    assert tc.put(f"{API}/tools/integrations/zendesk", headers=alice,
                  json={"credentials": {**ZENDESK_CREDS, "subdomain": "evil.com/x"}}).status_code == 422
    assert len(net.requests) == before

    tool = tc.post(f"{API}/tools", headers=alice, json={
        "name": "zendesk_lookup", "description": "Look up a Zendesk customer.", "type": "integration",
        "config": {"provider": "zendesk", "action": "lookup_user"}}).json()
    agent = make_agent(tc, alice)
    tc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=alice)
    result = call(tc, alice, agent, "zendesk_lookup", {"query": "ada@example.com"}).json()
    assert result["status"] == "success" and "ada@example.com" in result["content"]


def test_hubspot_connects_and_searches_contacts(tc, alice, net):
    def handler(request):
        assert request.headers["host"] == "api.hubapi.com"
        assert request.headers["authorization"] == "Bearer hs-test-token"
        if request.url.path == "/account-info/v3/details":
            return httpx.Response(200, json={"portalId": 12345})
        if request.url.path == "/crm/v3/objects/contacts/search":
            return httpx.Response(200, json={"results": [{"properties": {"firstname": "Ada", "lastname": "L", "email": "ada@example.com"}}]})
        return httpx.Response(404, json={})
    net.handler = handler

    connected = tc.put(f"{API}/tools/integrations/hubspot", headers=alice, json={"credentials": HUBSPOT_CREDS})
    assert connected.status_code == 200 and connected.json()["account_label"] == "12345"

    tool = tc.post(f"{API}/tools", headers=alice, json={
        "name": "hubspot_search", "description": "Search HubSpot contacts.", "type": "integration",
        "config": {"provider": "hubspot", "action": "search_contacts"}}).json()
    agent = make_agent(tc, alice)
    tc.put(f"{API}/agents/{agent}/tools/{tool['id']}", headers=alice)
    result = call(tc, alice, agent, "hubspot_search", {"query": "ada@example.com"}).json()
    assert result["status"] == "success" and "ada@example.com" in result["content"]

    # creating a contact is consequential: confirmation is always required
    create = tc.post(f"{API}/tools", headers=alice, json={
        "name": "hubspot_create", "description": "Create a HubSpot contact.", "type": "integration",
        "config": {"provider": "hubspot", "action": "create_contact"}, "requires_confirmation": False}).json()
    tc.put(f"{API}/agents/{agent}/tools/{create['id']}", headers=alice)
    first = call(tc, alice, agent, "hubspot_create", {"email": "new@example.com"}).json()
    assert first["status"] == "confirmation_required"
