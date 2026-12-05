"""Workspaces, membership, invitations, the permission matrix and agent isolation. No real email is ever sent."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models.agent import Agent
from app.models.workspace import Workspace, WorkspaceInvitation, WorkspaceMember
from app.services.email import EmailDeliveryError
from tests.conftest import AGENT_PAYLOAD, auth_headers, make_settings

API = "/api/v1"


class FakeEmail:
    """Stands in for SMTP: records messages, can be 'not configured' or fail."""

    def __init__(self, configured=True, fail=False):
        self.configured, self.fail, self.sent = configured, fail, []

    def send(self, to, subject, body):
        if self.fail:
            raise EmailDeliveryError("down")
        self.sent.append((to, subject, body))


def build(database, email=None, **settings):
    return TestClient(create_app(settings=make_settings(**settings), database=database, email_sender=email or FakeEmail(configured=False)))


@pytest.fixture
def mailbox():
    return FakeEmail()


@pytest.fixture
def app_client(database, mailbox):
    with build(database, mailbox) as c:
        yield c


def token_from(text: str) -> str:
    return text.split("token=")[1].split()[0].strip()


def team(client, headers, name="Acme"):
    return client.post(f"{API}/workspaces", json={"name": name}, headers=headers).json()["id"]


def invite(client, headers, ws, email, role="member"):
    return client.post(f"{API}/workspaces/{ws}/invitations", json={"email": email, "role": role}, headers=headers)


def join(client, mailbox, owner, ws, email, role="member"):
    """Invite `email` and accept as them; returns their auth headers."""
    r = invite(client, owner, ws, email, role)
    assert r.status_code == 201, r.text
    token = token_from(mailbox.sent[-1][2])
    h = auth_headers(client, email)
    assert client.post(f"{API}/invitations/accept", json={"token": token}, headers=h).status_code == 200
    return h


def member_id(client, headers, ws, email):
    return next(m["id"] for m in client.get(f"{API}/workspaces/{ws}/members", headers=headers).json() if m["email"] == email)


# ------------------------------------------------------------------ workspaces

def test_registration_creates_a_personal_workspace_with_an_owner_membership(app_client):
    h = auth_headers(app_client)
    current = app_client.get(f"{API}/workspaces/current", headers=h).json()
    assert current["is_personal"] is True and current["role"] == "owner" and current["member_count"] == 1
    assert "members:manage" in current["permissions"]
    members = app_client.get(f"{API}/workspaces/{current['id']}/members", headers=h).json()
    assert [(m["email"], m["role"], m["status"], m["is_you"]) for m in members] == [("alice@example.com", "owner", "active", True)]


def test_accounts_that_predate_workspaces_get_one_on_first_use(app_client, database):
    h = auth_headers(app_client)
    with next(database.session()) as db:
        for ws in db.scalars(select(Workspace)):
            db.query(WorkspaceMember).filter_by(workspace_id=ws.id).delete()
            db.delete(ws)
        db.commit()
    assert app_client.get(f"{API}/workspaces/current", headers=h).json()["role"] == "owner"
    assert len(app_client.get(f"{API}/workspaces", headers=h).json()) == 1  # still exactly one


def test_create_team_workspace_and_listing(app_client):
    h = auth_headers(app_client)
    ws = team(app_client, h, "  Acme  ")
    listed = app_client.get(f"{API}/workspaces", headers=h).json()
    assert [w["is_personal"] for w in listed] == [True, False] and listed[1]["name"] == "Acme" and listed[1]["role"] == "owner"
    assert app_client.patch(f"{API}/workspaces/{ws}", json={"name": "Acme Inc"}, headers=h).json()["name"] == "Acme Inc"
    assert app_client.post(f"{API}/workspaces", json={"name": "   "}, headers=h).status_code == 422


def test_workspace_limit(database):
    with build(database, workspaces_max_per_user=2) as c:
        h = auth_headers(c)
        assert team(c, h, "a") and team(c, h, "b")
        r = c.post(f"{API}/workspaces", json={"name": "c"}, headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "workspace_limit"


def test_other_workspaces_are_invisible(app_client):
    alice, bob = auth_headers(app_client), auth_headers(app_client, "bob@example.com")
    ws = team(app_client, alice)
    for call in (
        lambda: app_client.get(f"{API}/workspaces/{ws}", headers=bob),
        lambda: app_client.get(f"{API}/workspaces/{ws}/members", headers=bob),
        lambda: app_client.get(f"{API}/workspaces/{ws}/invitations", headers=bob),
        lambda: invite(app_client, bob, ws, "x@example.com"),
        lambda: app_client.patch(f"{API}/workspaces/{ws}", json={"name": "mine now"}, headers=bob),
        lambda: app_client.get(f"{API}/workspaces/{uuid.uuid4()}", headers=bob),
    ):
        assert call().status_code == 404
    assert [w["id"] for w in app_client.get(f"{API}/workspaces", headers=bob).json()] != [ws]
    assert app_client.get(f"{API}/workspaces", headers=None).status_code == 401


def test_members_list_never_includes_unrelated_users(app_client, mailbox):
    alice = auth_headers(app_client)
    auth_headers(app_client, "stranger@example.com")
    ws = team(app_client, alice)
    join(app_client, mailbox, alice, ws, "bob@example.com")
    emails = [m["email"] for m in app_client.get(f"{API}/workspaces/{ws}/members", headers=alice).json()]
    assert emails == ["alice@example.com", "bob@example.com"]
    assert [m["email"] for m in app_client.get(f"{API}/workspaces/{ws}/members?q=BOB", headers=alice).json()] == ["bob@example.com"]
    assert [m["email"] for m in app_client.get(f"{API}/workspaces/{ws}/members?role=owner", headers=alice).json()] == ["alice@example.com"]
    assert app_client.get(f"{API}/workspaces/{ws}/members?q=stranger", headers=alice).json() == []


def test_personal_workspace_cannot_be_shared(app_client):
    h = auth_headers(app_client)
    personal = app_client.get(f"{API}/workspaces/current", headers=h).json()["id"]
    r = invite(app_client, h, personal, "bob@example.com")
    assert r.status_code == 409 and r.json()["error"]["code"] == "personal_workspace"
    me = member_id(app_client, h, personal, "alice@example.com")
    assert app_client.delete(f"{API}/workspaces/{personal}/members/{me}", headers=h).status_code == 409


# ------------------------------------------------------------------ invitations

def test_invitation_by_email_hides_the_token_everywhere_but_the_email(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    r = invite(app_client, alice, ws, "Bob@Example.com", "viewer")
    body = r.json()
    assert r.status_code == 201 and body["delivery"] == "email" and body["email"] == "bob@example.com" and body["status"] == "pending"
    assert body["dev_accept_url"] is None
    to, subject, text = mailbox.sent[0]
    token = token_from(text)
    assert to == "bob@example.com" and "/invitations/accept#token=" in text and "Acme" in subject
    assert token not in r.text and token not in app_client.get(f"{API}/workspaces/{ws}/invitations", headers=alice).text


def test_only_the_hash_of_the_token_is_stored(app_client, mailbox, database):
    alice = auth_headers(app_client)
    invite(app_client, alice, team(app_client, alice), "bob@example.com")
    token = token_from(mailbox.sent[0][2])
    with next(database.session()) as db:
        stored = db.scalar(select(WorkspaceInvitation))
        assert stored.token_hash == hashlib.sha256(token.encode()).hexdigest() and token not in stored.token_hash
        assert len(token) >= 40


def test_without_email_the_development_flow_returns_the_link_and_says_nothing_was_sent(database):
    with build(database) as c:  # FakeEmail(configured=False), environment=test -> dev links on
        alice = auth_headers(c)
        r = invite(c, alice, team(c, alice), "bob@example.com")
        assert r.json()["delivery"] == "dev_link" and "/invitations/accept#token=" in r.json()["dev_accept_url"]
        bob = auth_headers(c, "bob@example.com")
        token = token_from(r.json()["dev_accept_url"])
        assert c.post(f"{API}/invitations/accept", json={"token": token}, headers=bob).status_code == 200


def test_without_email_and_without_dev_links_the_invitation_is_refused_honestly(database):
    with build(database, invitation_dev_links=False) as c:
        alice = auth_headers(c)
        ws = team(c, alice)
        r = invite(c, alice, ws, "bob@example.com")
        assert r.status_code == 503 and r.json()["error"]["code"] == "email_not_configured"
        assert c.get(f"{API}/workspaces/{ws}/invitations", headers=alice).json() == []  # nothing pretends to have been sent


def test_dev_links_cannot_be_enabled_in_production():
    with pytest.raises(ValueError, match="INVITATION_DEV_LINKS"):
        make_settings(environment="production", invitation_dev_links=True, cors_origins="https://app.example.com")


def test_a_failed_delivery_creates_no_usable_invitation(database):
    with build(database, FakeEmail(fail=True)) as c:
        alice = auth_headers(c)
        ws = team(c, alice)
        r = invite(c, alice, ws, "bob@example.com")
        assert r.status_code == 502 and r.json()["error"]["code"] == "email_delivery_failed"
        assert c.get(f"{API}/workspaces/{ws}/invitations?status=pending", headers=alice).json() == []
        assert invite(c, alice, ws, "bob@example.com").status_code == 502  # and it can be retried (no stuck pending row)


def test_accept_adds_the_member_with_the_invited_role(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    bob = join(app_client, mailbox, alice, ws, "bob@example.com", "admin")
    members = {m["email"]: m for m in app_client.get(f"{API}/workspaces/{ws}/members", headers=alice).json()}
    assert members["bob@example.com"]["role"] == "admin" and members["bob@example.com"]["status"] == "active"
    assert ws in [w["id"] for w in app_client.get(f"{API}/workspaces", headers=bob).json()]
    states = app_client.get(f"{API}/workspaces/{ws}/invitations", headers=alice).json()
    assert [i["status"] for i in states] == ["accepted"] and states[0]["accepted_at"]


def test_lookup_shows_what_the_invitation_is_for_to_the_invited_account_only(app_client, mailbox):
    alice = auth_headers(app_client)
    invite(app_client, alice, team(app_client, alice, "Acme"), "bob@example.com", "viewer")
    token = token_from(mailbox.sent[0][2])
    bob, carol = auth_headers(app_client, "bob@example.com"), auth_headers(app_client, "carol@example.com")
    seen = app_client.post(f"{API}/invitations/lookup", json={"token": token}, headers=bob).json()
    assert (seen["workspace_name"], seen["role"], seen["already_member"]) == ("Acme", "viewer", False)
    wrong = app_client.post(f"{API}/invitations/lookup", json={"token": token}, headers=carol)
    assert wrong.status_code == 403 and "Acme" not in wrong.text  # a stranger holding the link learns nothing
    assert app_client.post(f"{API}/invitations/lookup", json={"token": token}).status_code == 401


def test_the_wrong_account_cannot_accept_and_does_not_burn_the_invitation(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    invite(app_client, alice, ws, "bob@example.com")
    token = token_from(mailbox.sent[0][2])
    carol = auth_headers(app_client, "carol@example.com")
    r = app_client.post(f"{API}/invitations/accept", json={"token": token}, headers=carol)
    assert r.status_code == 403 and r.json()["error"]["code"] == "invitation_wrong_account"
    assert "carol@example.com" not in [m["email"] for m in app_client.get(f"{API}/workspaces/{ws}/members", headers=alice).json()]
    bob = auth_headers(app_client, "bob@example.com")
    assert app_client.post(f"{API}/invitations/accept", json={"token": token}, headers=bob).status_code == 200


def test_a_token_works_once(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    invite(app_client, alice, ws, "bob@example.com")
    token = token_from(mailbox.sent[0][2])
    bob = auth_headers(app_client, "bob@example.com")
    assert app_client.post(f"{API}/invitations/accept", json={"token": token}, headers=bob).status_code == 200
    again = app_client.post(f"{API}/invitations/accept", json={"token": token}, headers=bob)
    assert again.status_code == 400 and again.json()["error"]["code"] == "invitation_invalid"
    # even after being removed, the used link cannot bring them back
    app_client.delete(f"{API}/workspaces/{ws}/members/{member_id(app_client, alice, ws, 'bob@example.com')}", headers=alice)
    assert app_client.post(f"{API}/invitations/accept", json={"token": token}, headers=bob).status_code == 400


def test_expired_invitations_are_refused_and_reported_as_expired(database, mailbox):
    with build(database, mailbox) as c:
        alice = auth_headers(c)
        ws = team(c, alice)
        invite(c, alice, ws, "bob@example.com")
        token = token_from(mailbox.sent[0][2])
        with next(database.session()) as db:
            inv = db.scalar(select(WorkspaceInvitation))
            inv.expires_at = datetime.now(UTC) - timedelta(minutes=1)
            db.commit()
        assert c.get(f"{API}/workspaces/{ws}/invitations", headers=alice).json()[0]["status"] == "expired"
        bob = auth_headers(c, "bob@example.com")
        r = c.post(f"{API}/invitations/accept", json={"token": token}, headers=bob)
        assert r.status_code == 410 and r.json()["error"]["code"] == "invitation_expired"
        # an expired one no longer blocks a new invitation to the same address
        assert invite(c, alice, ws, "bob@example.com").status_code == 201


def test_expiry_is_configurable(database, mailbox):
    with build(database, mailbox, invitation_expire_hours=2) as c:
        alice = auth_headers(c)
        body = invite(c, alice, team(c, alice), "bob@example.com").json()
        remaining = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        remaining = remaining if remaining.tzinfo else remaining.replace(tzinfo=UTC)
        assert timedelta(minutes=100) < remaining - datetime.now(UTC) <= timedelta(hours=2)


def test_cancelled_invitations_stop_working(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    inv = invite(app_client, alice, ws, "bob@example.com").json()
    token = token_from(mailbox.sent[0][2])
    assert app_client.delete(f"{API}/workspaces/{ws}/invitations/{inv['id']}", headers=alice).status_code == 204
    assert app_client.get(f"{API}/workspaces/{ws}/invitations", headers=alice).json()[0]["status"] == "cancelled"
    bob = auth_headers(app_client, "bob@example.com")
    assert app_client.post(f"{API}/invitations/accept", json={"token": token}, headers=bob).status_code == 400
    assert invite(app_client, alice, ws, "bob@example.com").status_code == 201  # a cancelled one frees the address


def test_resend_replaces_the_token(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    inv = invite(app_client, alice, ws, "bob@example.com").json()
    old = token_from(mailbox.sent[0][2])
    r = app_client.post(f"{API}/workspaces/{ws}/invitations/{inv['id']}/resend", headers=alice)
    assert r.status_code == 200 and r.json()["send_count"] == 2 and len(mailbox.sent) == 2
    new = token_from(mailbox.sent[1][2])
    assert new != old
    bob = auth_headers(app_client, "bob@example.com")
    assert app_client.post(f"{API}/invitations/accept", json={"token": old}, headers=bob).status_code == 400
    assert app_client.post(f"{API}/invitations/accept", json={"token": new}, headers=bob).status_code == 200
    assert app_client.post(f"{API}/workspaces/{ws}/invitations/{inv['id']}/resend", headers=alice).status_code == 400  # accepted


def test_duplicate_invitations_and_memberships_are_refused(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    assert invite(app_client, alice, ws, "bob@example.com").status_code == 201
    dup = invite(app_client, alice, ws, "BOB@example.com")
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "invitation_exists"
    join_token = token_from(mailbox.sent[0][2])
    bob = auth_headers(app_client, "bob@example.com")
    app_client.post(f"{API}/invitations/accept", json={"token": join_token}, headers=bob)
    member = invite(app_client, alice, ws, "bob@example.com")
    assert member.status_code == 409 and member.json()["error"]["code"] == "already_member"
    assert invite(app_client, alice, ws, "not-an-email").status_code == 422
    assert invite(app_client, alice, ws, "x@example.com", "superuser").status_code == 422


def test_invitation_endpoints_are_rate_limited(database, mailbox):
    with build(database, mailbox, rate_limit_invite_max=2) as c:
        alice = auth_headers(c)
        ws = team(c, alice)
        assert invite(c, alice, ws, "a@example.com").status_code == 201
        assert invite(c, alice, ws, "b@example.com").status_code == 201
        assert invite(c, alice, ws, "c@example.com").status_code == 429


def test_token_guessing_is_rate_limited(database, mailbox):
    with build(database, mailbox, rate_limit_invite_accept_max=3) as c:
        h = auth_headers(c)
        codes = [c.post(f"{API}/invitations/accept", json={"token": "x" * 43}, headers=h).status_code for _ in range(5)]
        assert codes == [400, 400, 400, 429, 429]


# ------------------------------------------------------------------ roles and escalation

def seeded(client, mailbox):
    """owner Alice + admin Dana + member Mia + viewer Vic in one team workspace."""
    alice = auth_headers(client)
    ws = team(client, alice)
    people = {"alice": alice}
    for name, role in (("dana", "admin"), ("mia", "member"), ("vic", "viewer")):
        people[name] = join(client, mailbox, alice, ws, f"{name}@example.com", role)
    return ws, people


def test_only_owners_and_admins_can_manage_invitations_and_members(app_client, mailbox):
    ws, p = seeded(app_client, mailbox)
    for who in ("mia", "vic"):
        assert invite(app_client, p[who], ws, "z@example.com").status_code == 403
        assert app_client.get(f"{API}/workspaces/{ws}/invitations", headers=p[who]).status_code == 403
        target = member_id(app_client, p["alice"], ws, "dana@example.com")  # somebody else (leaving yourself is allowed)
        assert app_client.patch(f"{API}/workspaces/{ws}/members/{target}", json={"role": "member"}, headers=p[who]).status_code == 403
        assert app_client.delete(f"{API}/workspaces/{ws}/members/{target}", headers=p[who]).status_code == 403
        assert app_client.get(f"{API}/workspaces/{ws}/members", headers=p[who]).status_code == 200  # everyone can see the team
        assert app_client.patch(f"{API}/workspaces/{ws}", json={"name": "x"}, headers=p[who]).status_code == 403


def test_admins_cannot_hand_out_or_touch_owner_and_admin_roles(app_client, mailbox):
    ws, p = seeded(app_client, mailbox)
    dana = p["dana"]
    assert invite(app_client, dana, ws, "n@example.com", "admin").status_code == 403
    assert invite(app_client, dana, ws, "n@example.com", "owner").status_code == 403
    assert invite(app_client, dana, ws, "n@example.com", "viewer").status_code == 201
    mia, alice_id = member_id(app_client, dana, ws, "mia@example.com"), member_id(app_client, dana, ws, "alice@example.com")
    assert app_client.patch(f"{API}/workspaces/{ws}/members/{mia}", json={"role": "admin"}, headers=dana).status_code == 403
    assert app_client.patch(f"{API}/workspaces/{ws}/members/{mia}", json={"role": "viewer"}, headers=dana).status_code == 200
    assert app_client.patch(f"{API}/workspaces/{ws}/members/{alice_id}", json={"role": "viewer"}, headers=dana).status_code == 403
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{alice_id}", headers=dana).status_code == 403
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{mia}", headers=dana).status_code == 204


def test_nobody_can_promote_themselves(app_client, mailbox):
    ws, p = seeded(app_client, mailbox)
    for who, email in (("mia", "mia@example.com"), ("dana", "dana@example.com"), ("vic", "vic@example.com")):
        me = member_id(app_client, p["alice"], ws, email)
        assert app_client.patch(f"{API}/workspaces/{ws}/members/{me}", json={"role": "owner"}, headers=p[who]).status_code == 403
    roles = {m["email"]: m["role"] for m in app_client.get(f"{API}/workspaces/{ws}/members", headers=p["alice"]).json()}
    assert roles == {"alice@example.com": "owner", "dana@example.com": "admin", "mia@example.com": "member", "vic@example.com": "viewer"}


def test_last_owner_cannot_be_removed_or_demoted_and_ownership_can_be_transferred(app_client, mailbox):
    ws, p = seeded(app_client, mailbox)
    alice, me = p["alice"], member_id(app_client, p["alice"], ws, "alice@example.com")
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{me}", headers=alice).json()["error"]["code"] == "last_owner"
    dana = member_id(app_client, alice, ws, "dana@example.com")
    assert app_client.patch(f"{API}/workspaces/{ws}/members/{me}", json={"role": "admin"}, headers=alice).status_code == 403  # not even self
    assert app_client.patch(f"{API}/workspaces/{ws}/members/{dana}", json={"role": "owner"}, headers=alice).status_code == 200
    # now two owners: Dana (promoted) can demote Alice, but cannot then remove the one who is left
    assert app_client.patch(f"{API}/workspaces/{ws}/members/{me}", json={"role": "member"}, headers=p["dana"]).status_code == 200
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{dana}", headers=p["dana"]).json()["error"]["code"] == "last_owner"
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{me}", headers=alice).status_code == 204  # a non-owner may leave


def test_an_owner_can_leave_once_another_owner_exists(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    bob = join(app_client, mailbox, alice, ws, "bob@example.com", "owner")
    mine = member_id(app_client, alice, ws, "alice@example.com")
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{mine}", headers=alice).status_code == 204
    assert app_client.get(f"{API}/workspaces/{ws}", headers=alice).status_code == 404
    assert app_client.get(f"{API}/workspaces/{ws}", headers=bob).status_code == 200


def test_members_of_another_workspace_cannot_be_targeted_through_this_one(app_client, mailbox):
    alice = auth_headers(app_client)
    ws1, ws2 = team(app_client, alice, "One"), team(app_client, alice, "Two")
    join(app_client, mailbox, alice, ws2, "bob@example.com")
    bobs = member_id(app_client, alice, ws2, "bob@example.com")
    assert app_client.delete(f"{API}/workspaces/{ws1}/members/{bobs}", headers=alice).status_code == 404
    assert app_client.patch(f"{API}/workspaces/{ws1}/members/{bobs}", json={"role": "viewer"}, headers=alice).status_code == 404


# ------------------------------------------------------------------ resources: agents

def make_agent(client, headers, ws=None, name="Support Bot"):
    body = {**AGENT_PAYLOAD, "name": name, **({"workspace_id": ws} if ws else {})}
    return client.post(f"{API}/agents", json=body, headers=headers)


def test_personal_agents_still_work_exactly_as_before(app_client):
    h = auth_headers(app_client)
    agent = make_agent(app_client, h).json()
    personal = app_client.get(f"{API}/workspaces/current", headers=h).json()["id"]
    assert agent["workspace_id"] == personal
    assert [a["id"] for a in app_client.get(f"{API}/agents", headers=h).json()] == [agent["id"]]
    assert app_client.patch(f"{API}/agents/{agent['id']}", json={"name": "Renamed"}, headers=h).status_code == 200
    assert app_client.delete(f"{API}/agents/{agent['id']}", headers=h).status_code == 204


def test_agents_from_before_workspaces_stay_with_their_owner(app_client, database):
    h = auth_headers(app_client)
    other = auth_headers(app_client, "bob@example.com")
    agent_id = make_agent(app_client, h).json()["id"]
    with next(database.session()) as db:
        db.get(Agent, uuid.UUID(agent_id)).workspace_id = None  # as if created before this feature
        db.commit()
    assert [a["id"] for a in app_client.get(f"{API}/agents", headers=h).json()] == [agent_id]
    assert app_client.get(f"{API}/agents/{agent_id}", headers=h).status_code == 200
    assert app_client.get(f"{API}/agents/{agent_id}", headers=other).status_code == 404


def test_team_agents_are_shared_by_role(app_client, mailbox):
    ws, p = seeded(app_client, mailbox)
    dana_agent = make_agent(app_client, p["dana"], ws, "Team Bot").json()
    aid = dana_agent["id"]
    # everyone in the workspace can read it, and it is listed in the workspace
    for who in p:
        assert app_client.get(f"{API}/agents/{aid}", headers=p[who]).status_code == 200
        assert aid in [a["id"] for a in app_client.get(f"{API}/agents?workspace_id={ws}", headers=p[who]).json()]
    # ...but not in anyone's personal list
    assert aid not in [a["id"] for a in app_client.get(f"{API}/agents", headers=p["mia"]).json()]
    # viewer: read only
    assert app_client.patch(f"{API}/agents/{aid}", json={"name": "x"}, headers=p["vic"]).status_code == 403
    assert app_client.delete(f"{API}/agents/{aid}", headers=p["vic"]).status_code == 403
    assert make_agent(app_client, p["vic"], ws, "V").status_code == 403
    # member: creates, and manages only their own
    assert app_client.patch(f"{API}/agents/{aid}", json={"name": "x"}, headers=p["mia"]).status_code == 403
    mine = make_agent(app_client, p["mia"], ws, "Mia Bot")
    assert mine.status_code == 201
    assert app_client.patch(f"{API}/agents/{mine.json()['id']}", json={"name": "Mia Bot 2"}, headers=p["mia"]).status_code == 200
    # owner and admin manage everything
    assert app_client.patch(f"{API}/agents/{mine.json()['id']}", json={"name": "By Alice"}, headers=p["alice"]).status_code == 200
    assert app_client.delete(f"{API}/agents/{mine.json()['id']}", headers=p["dana"]).status_code == 204


def test_agents_of_a_workspace_are_invisible_to_outsiders_even_with_the_id(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    aid = make_agent(app_client, alice, ws).json()["id"]
    eve = auth_headers(app_client, "eve@example.com")
    assert app_client.get(f"{API}/agents/{aid}", headers=eve).status_code == 404
    assert app_client.patch(f"{API}/agents/{aid}", json={"name": "x"}, headers=eve).status_code == 404
    assert app_client.delete(f"{API}/agents/{aid}", headers=eve).status_code == 404
    assert app_client.get(f"{API}/agents?workspace_id={ws}", headers=eve).status_code == 404
    assert make_agent(app_client, eve, ws, "Sneaky").status_code == 404


def test_a_removed_member_loses_access_immediately(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    bob = join(app_client, mailbox, alice, ws, "bob@example.com", "admin")
    aid = make_agent(app_client, alice, ws).json()["id"]
    assert app_client.get(f"{API}/agents/{aid}", headers=bob).status_code == 200
    assert app_client.delete(f"{API}/workspaces/{ws}/members/{member_id(app_client, alice, ws, 'bob@example.com')}", headers=alice).status_code == 204
    # the very same token no longer works for anything in the workspace
    assert app_client.get(f"{API}/agents/{aid}", headers=bob).status_code == 404
    assert app_client.get(f"{API}/agents?workspace_id={ws}", headers=bob).status_code == 404
    assert app_client.get(f"{API}/workspaces/{ws}/members", headers=bob).status_code == 404
    assert app_client.patch(f"{API}/agents/{aid}", json={"name": "x"}, headers=bob).status_code == 404


def test_a_role_change_applies_immediately(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    bob = join(app_client, mailbox, alice, ws, "bob@example.com", "member")
    aid = make_agent(app_client, alice, ws).json()["id"]
    assert app_client.patch(f"{API}/agents/{aid}", json={"name": "x"}, headers=bob).status_code == 403
    app_client.patch(f"{API}/workspaces/{ws}/members/{member_id(app_client, alice, ws, 'bob@example.com')}", json={"role": "admin"}, headers=alice)
    assert app_client.patch(f"{API}/agents/{aid}", json={"name": "x"}, headers=bob).status_code == 200


def test_tools_and_their_secrets_stay_private_to_their_owner(app_client, mailbox):
    alice = auth_headers(app_client)
    ws = team(app_client, alice)
    bob = join(app_client, mailbox, alice, ws, "bob@example.com", "admin")
    tool = app_client.post(f"{API}/tools", json={
        "name": "calc", "description": "Calculator tool for exact arithmetic.", "type": "function", "config": {"function": "calculator"}, "input_schema": [],
    }, headers=alice)
    assert app_client.get(f"{API}/tools", headers=bob).json() == []
    if tool.status_code == 201:
        assert app_client.get(f"{API}/tools/{tool.json()['id']}", headers=bob).status_code == 404
