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


PROVIDERS: dict[str, Provider] = {GitHub.provider.key: GitHub.provider}
_IMPLEMENTATIONS = {"github": GitHub}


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
