"""Integration registry. A provider declares the credentials it needs, how to VALIDATE them against the real service,
and the actions a tool may perform with them. A connection is only ever stored as "connected" after the provider has
accepted the credentials; nothing is faked.

Add a provider by writing a class like GitHub below and registering it in PROVIDERS. All outbound calls go through
send_request (SSRF-safe, size/time limited). Consequential actions (those that change something outside AwaazAI) are
marked and always need the user's confirmation, whatever the tool's own setting says.
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.services.tools.http_exec import HttpResult, HttpToolError, send_request

REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


class IntegrationError(Exception):
    """Safe, user-presentable failure. `rejected` means the credentials themselves were refused."""

    def __init__(self, message: str, rejected: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.rejected = rejected


@dataclass(frozen=True)
class Action:
    name: str
    title: str
    description: str
    params: list[dict[str, Any]] = field(default_factory=list)
    consequential: bool = False


@dataclass(frozen=True)
class Provider:
    key: str
    title: str
    description: str
    credentials: list[dict[str, str]]  # [{name, label, help}] values are always treated as secret
    actions: dict[str, Action]
    needs_repo: bool = False
    setup_help: str = ""


class GitHub:
    API = "https://api.github.com"
    provider = Provider(
        key="github",
        title="GitHub",
        description="Read open issues and create issues in ONE repository that you choose when you add the tool.",
        credentials=[{"name": "token", "label": "Personal access token", "help": "A fine-grained token with Issues read/write on the repository."}],
        actions={
            "list_issues": Action("list_issues", "List issues", "List recent issues of the repository.",
                                  [{"name": "state", "type": "string", "description": "Which issues", "required": False, "enum": ["open", "closed", "all"]}]),
            "create_issue": Action("create_issue", "Create an issue", "Open a new issue in the repository.",
                                   [{"name": "title", "type": "string", "description": "Issue title", "required": True},
                                    {"name": "body", "type": "string", "description": "Issue description", "required": False}],
                                   consequential=True),
        },
        needs_repo=True,
        setup_help="GitHub → Settings → Developer settings → Fine-grained tokens. Grant access to the repository with Issues: Read and write.",
    )

    @staticmethod
    def _headers(credentials: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {credentials['token']}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    @classmethod
    def _call(cls, method, path, credentials, ctx, *, params=None, body=None) -> HttpResult:
        try:
            return send_request(method=method, url=f"{cls.API}{path}", headers=cls._headers(credentials), params=params, json_body=body,
                                timeout=8, max_bytes=64 * 1024, resolver=ctx["resolver"], transport=ctx["transport"])
        except HttpToolError as exc:
            raise IntegrationError(f"Could not reach GitHub: {exc.message}") from None

    @classmethod
    def validate(cls, credentials: dict[str, Any], ctx) -> str:
        """Ask GitHub who this token belongs to. Returns the account login."""
        response = cls._call("GET", "/user", credentials, ctx)
        if response.status_code in (401, 403):
            raise IntegrationError("GitHub rejected this token.", rejected=True)
        if response.status_code != 200:
            raise IntegrationError(f"GitHub could not validate the token (HTTP {response.status_code}).")
        try:
            return str(json.loads(response.text)["login"])[:100]
        except (ValueError, KeyError, TypeError):
            raise IntegrationError("GitHub returned an unexpected answer while validating the token.") from None

    @classmethod
    def run(cls, action: str, config: dict[str, Any], credentials: dict[str, Any], args: dict[str, Any], ctx) -> str:
        repo = config.get("repo", "")
        if not REPO_RE.match(repo):
            raise IntegrationError("The tool has no valid repository configured.")
        if action == "list_issues":
            response = cls._call("GET", f"/repos/{repo}/issues", credentials, ctx, params={"state": args.get("state", "open"), "per_page": 10})
            cls._check(response)
            issues = [i for i in json.loads(response.text) if "pull_request" not in i]
            if not issues:
                return "No issues found."
            return "\n".join(f"#{i['number']} [{i['state']}] {str(i['title'])[:200]}" for i in issues)
        if action == "create_issue":
            response = cls._call("POST", f"/repos/{repo}/issues", credentials, ctx, body={"title": args["title"], **({"body": args["body"]} if args.get("body") else {})})
            cls._check(response, created=True)
            data = json.loads(response.text)
            return f"Created issue #{data['number']}: {data['html_url']}"
        raise IntegrationError("Unknown action.")

    @staticmethod
    def _check(response: HttpResult, created: bool = False) -> None:
        if response.status_code in (401, 403):
            raise IntegrationError("GitHub refused the request: check the token's repository permissions.", rejected=True)
        if response.status_code == 404:
            raise IntegrationError("GitHub could not find that repository (or the token cannot see it).")
        if response.status_code != (201 if created else 200):
            raise IntegrationError(f"GitHub answered with an error (HTTP {response.status_code}).")


SUBDOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$")


class Zendesk:
    """Zendesk Support: API-token auth (email + token), tickets and user lookup. Host is fixed to *.zendesk.com."""

    provider = Provider(
        key="zendesk",
        title="Zendesk",
        description="Create support tickets and look up customers in your Zendesk Support account during a call.",
        credentials=[
            {"name": "subdomain", "label": "Subdomain", "help": "Your Zendesk subdomain, e.g. acme (we call acme.zendesk.com)."},
            {"name": "email", "label": "Agent email", "help": "The email of the Zendesk agent the API token belongs to."},
            {"name": "api_token", "label": "API token", "help": "Zendesk Admin Center → Apps and integrations → API → Zendesk API tokens."},
        ],
        actions={
            "create_ticket": Action("create_ticket", "Create a ticket", "Open a new support ticket for the caller.",
                                    [{"name": "subject", "type": "string", "description": "Ticket subject", "required": True},
                                     {"name": "description", "type": "string", "description": "What the caller needs", "required": False}],
                                    consequential=True),
            "lookup_user": Action("lookup_user", "Look up a customer", "Find Zendesk users matching an email address or name.",
                                  [{"name": "query", "type": "string", "description": "Email address or name to search", "required": True}]),
        },
        setup_help="zendesk.com → Admin Center → Apps and integrations → Zendesk API → create a token.",
    )

    @classmethod
    def _host(cls, credentials: dict[str, Any]) -> str:
        subdomain = str(credentials.get("subdomain", "")).strip().lower()
        if not SUBDOMAIN_RE.match(subdomain):
            raise IntegrationError("Enter your Zendesk subdomain only (the part before .zendesk.com).")
        return f"https://{subdomain}.zendesk.com"

    @classmethod
    def _auth(cls, credentials: dict[str, Any]) -> str:
        import base64
        email = str(credentials.get("email", "")).strip()
        token = str(credentials.get("api_token", "")).strip()
        return "Basic " + base64.b64encode(f"{email}/token:{token}".encode()).decode()

    @classmethod
    def _call(cls, method, path, credentials, ctx, *, params=None, body=None) -> HttpResult:
        try:
            return send_request(method=method, url=f"{cls._host(credentials)}{path}", headers={"Authorization": cls._auth(credentials)},
                                params=params, json_body=body, timeout=8, max_bytes=64 * 1024,
                                resolver=ctx["resolver"], transport=ctx["transport"])
        except HttpToolError as exc:
            raise IntegrationError(f"Could not reach Zendesk: {exc.message}") from None

    @classmethod
    def validate(cls, credentials: dict[str, Any], ctx) -> str:
        response = cls._call("GET", "/api/v2/users/me.json", credentials, ctx)
        if response.status_code in (401, 403):
            raise IntegrationError("Zendesk rejected the subdomain, email or API token.", rejected=True)
        if response.status_code != 200:
            raise IntegrationError(f"Zendesk could not validate the credentials (HTTP {response.status_code}).")
        try:
            return str(json.loads(response.text)["user"]["email"])[:100]
        except (ValueError, KeyError, TypeError):
            raise IntegrationError("Zendesk returned an unexpected answer while validating the credentials.") from None

    @classmethod
    def run(cls, action: str, config: dict[str, Any], credentials: dict[str, Any], args: dict[str, Any], ctx) -> str:
        if action == "lookup_user":
            response = cls._call("GET", "/api/v2/users/search.json", credentials, ctx, params={"query": args["query"]})
            cls._check(response)
            users = json.loads(response.text).get("users", [])[:5]
            if not users:
                return "No Zendesk users found for that search."
            return "\n".join(f"{u.get('name') or u.get('email')} <{u.get('email')}> (user {u.get('id')})" for u in users)
        if action == "create_ticket":
            body = {"ticket": {"subject": args["subject"], "comment": {"body": args.get("description") or args["subject"]}}}
            response = cls._call("POST", "/api/v2/tickets.json", credentials, ctx, body=body)
            cls._check(response, created=True)
            ticket = json.loads(response.text).get("ticket", {})
            return f"Created Zendesk ticket #{ticket.get('id')}: {ticket.get('url') or ''}".strip()
        raise IntegrationError("Unknown action.")

    @staticmethod
    def _check(response: HttpResult, created: bool = False) -> None:
        if response.status_code in (401, 403):
            raise IntegrationError("Zendesk refused the request: check the API token's permissions.", rejected=True)
        if response.status_code == 404:
            raise IntegrationError("Zendesk could not find that resource.")
        if response.status_code != (201 if created else 200):
            raise IntegrationError(f"Zendesk answered with an error (HTTP {response.status_code}).")


class HubSpot:
    """HubSpot CRM: private-app access token, contact lookup and creation."""

    API = "https://api.hubapi.com"
    provider = Provider(
        key="hubspot",
        title="HubSpot",
        description="Look up contacts and create them in your HubSpot CRM during a call.",
        credentials=[{"name": "access_token", "label": "Private app access token", "help": "HubSpot → Development → Private Apps → create one with crm.objects.contacts read/write."}],
        actions={
            "search_contacts": Action("search_contacts", "Search contacts", "Find CRM contacts by email or name.",
                                      [{"name": "query", "type": "string", "description": "Email address or name to search", "required": True}]),
            "create_contact": Action("create_contact", "Create a contact", "Add a new contact to the CRM.",
                                     [{"name": "email", "type": "string", "description": "Contact email", "required": True},
                                      {"name": "first_name", "type": "string", "description": "First name", "required": False},
                                      {"name": "last_name", "type": "string", "description": "Last name", "required": False}],
                                     consequential=True),
        },
        setup_help="app.hubspot.com → Development → Private Apps → access token with CRM scopes.",
    )

    @classmethod
    def _headers(cls, credentials: dict[str, Any]) -> dict[str, str]:
        return {"Authorization": f"Bearer {credentials['access_token']}"}

    @classmethod
    def _call(cls, method, path, credentials, ctx, *, params=None, body=None) -> HttpResult:
        try:
            return send_request(method=method, url=f"{cls.API}{path}", headers=cls._headers(credentials), params=params,
                                json_body=body, timeout=8, max_bytes=64 * 1024, resolver=ctx["resolver"], transport=ctx["transport"])
        except HttpToolError as exc:
            raise IntegrationError(f"Could not reach HubSpot: {exc.message}") from None

    @classmethod
    def validate(cls, credentials: dict[str, Any], ctx) -> str:
        response = cls._call("GET", "/account-info/v3/details", credentials, ctx)
        if response.status_code in (401, 403):
            raise IntegrationError("HubSpot rejected this access token.", rejected=True)
        if response.status_code != 200:
            raise IntegrationError(f"HubSpot could not validate the token (HTTP {response.status_code}).")
        try:
            return str(json.loads(response.text)["portalId"])[:100]
        except (ValueError, KeyError, TypeError):
            raise IntegrationError("HubSpot returned an unexpected answer while validating the token.") from None

    @classmethod
    def run(cls, action: str, config: dict[str, Any], credentials: dict[str, Any], args: dict[str, Any], ctx) -> str:
        if action == "search_contacts":
            filters = []
            if "@" in args["query"]:
                filters.append({"propertyName": "email", "operator": "EQ", "value": args["query"]})
            else:
                filters.append({"propertyName": "lastname", "operator": "CONTAINS_TOKEN", "value": args["query"]})
            response = cls._call("POST", "/crm/v3/objects/contacts/search", credentials, ctx,
                                 body={"filterGroups": [{"filters": filters}], "properties": ["firstname", "lastname", "email"], "limit": 5})
            cls._check(response)
            results = json.loads(response.text).get("results", [])
            if not results:
                return "No HubSpot contacts found for that search."
            return "\n".join(
                f"{(p.get('firstname') or '')} {(p.get('lastname') or '')}".strip() + f" <{p.get('email')}>" if p.get("email") else str(p.get("id"))
                for p in (r.get("properties", {}) for r in results)
            )
        if action == "create_contact":
            properties = {"email": args["email"]}
            if args.get("first_name"):
                properties["firstname"] = args["first_name"]
            if args.get("last_name"):
                properties["lastname"] = args["last_name"]
            response = cls._call("POST", "/crm/v3/objects/contacts", credentials, ctx, body={"properties": properties})
            cls._check(response, created=True)
            data = json.loads(response.text)
            return f"Created HubSpot contact {data.get('id')}"
        raise IntegrationError("Unknown action.")

    @staticmethod
    def _check(response: HttpResult, created: bool = False) -> None:
        if response.status_code in (401, 403):
            raise IntegrationError("HubSpot refused the request: check the token's CRM permissions.", rejected=True)
        if response.status_code == 404:
            raise IntegrationError("HubSpot could not find that resource.")
        if response.status_code != (201 if created else 200):
            raise IntegrationError(f"HubSpot answered with an error (HTTP {response.status_code}).")


PROVIDERS: dict[str, Provider] = {p.key: p for p in (GitHub.provider, Zendesk.provider, HubSpot.provider)}
_IMPLEMENTATIONS = {"github": GitHub, "zendesk": Zendesk, "hubspot": HubSpot}


def implementation(key: str):
    return _IMPLEMENTATIONS[key]


def describe() -> list[dict[str, Any]]:
    return [
        {
            "provider": p.key, "title": p.title, "description": p.description, "credentials": p.credentials,
            "needs_repo": p.needs_repo, "setup_help": p.setup_help,
            "actions": [{"name": a.name, "title": a.title, "description": a.description, "input_schema": a.params, "consequential": a.consequential} for a in p.actions.values()],
        }
        for p in PROVIDERS.values()
    ]
