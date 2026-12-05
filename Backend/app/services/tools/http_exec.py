"""Outbound HTTP for tools, with the same SSRF defences as website ingestion (see knowledge/safe_fetch.py):

  1. http/https only, standard ports 80/443, no credentials in the URL, no internal host names, no numeric hosts.
  2. The host is resolved HERE and every address must be public (loopback, private, link-local incl. cloud metadata,
     CGNAT, multicast, IPv4-mapped forms are refused).
  3. The connection goes to the address we validated (pinned) with the original Host header and TLS server name, so a
     second DNS answer cannot swap in an internal address (DNS rebinding).
  4. Redirects are followed manually (GET only, a few at most) and EVERY hop is validated again. Credentials supplied
     for the tool are dropped when a redirect changes the host.
  5. Environment proxies are ignored. Time and response size are capped; the response is truncated, never unbounded.
"""

import json
import logging
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urljoin, urlunsplit

import httpx

from app.core.errors import AppError
from app.services.knowledge.safe_fetch import Resolver, Target, parse_url, resolve_public, system_resolver

logger = logging.getLogger(__name__)

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
FORBIDDEN_HEADERS = {"host", "content-length", "transfer-encoding", "connection", "upgrade", "te", "trailer", "proxy-authorization", "x-forwarded-for", "x-forwarded-host", "x-real-ip"}
MAX_REQUEST_BODY_BYTES = 64 * 1024
USER_AGENT = "AwaazAI-Tools/1.0"
_TEXT_TYPES = ("application/json", "application/xml", "application/xhtml+xml", "application/x-ndjson", "application/javascript")


class HttpToolError(Exception):
    """A failed request with a SAFE, user-presentable message (never provider internals)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class HttpResult:
    status_code: int
    content_type: str
    text: str
    truncated: bool
    final_url: str


def _is_text(content_type: str) -> bool:
    return content_type.startswith("text/") or content_type in _TEXT_TYPES or content_type.endswith(("+json", "+xml"))


def send_request(
    *,
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    params: dict[str, object] | None = None,
    json_body: object | None = None,
    timeout: float = 8.0,
    max_bytes: int = 32 * 1024,
    max_redirects: int = 3,
    resolver: Resolver = system_resolver,
    transport: httpx.BaseTransport | None = None,
) -> HttpResult:
    method = method.upper()
    if method not in METHODS:
        raise HttpToolError("invalid_method", "Unsupported HTTP method.")
    body_bytes = None
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode()
        if len(body_bytes) > MAX_REQUEST_BODY_BYTES:
            raise HttpToolError("request_too_large", "The request body is too large.")
    deadline = time.monotonic() + timeout
    user_headers = {k: v for k, v in (headers or {}).items() if k.lower() not in FORBIDDEN_HEADERS}
    current, query, original_host = url, urlencode(params or {}, doseq=False), None
    for _hop in range(max_redirects + 1):
        try:
            target = parse_url(current)
            addresses = resolve_public(target, resolver)
        except AppError as exc:  # UnsafeUrlError / WebsiteFetchError carry safe messages
            code = "url_blocked" if exc.code == "url_not_allowed" else "dns_failed"
            raise HttpToolError(code, exc.message) from None
        original_host = original_host or target.host
        send_headers = user_headers if target.host == original_host else {}  # never forward credentials to another host
        outcome = _one_hop(method, target, addresses, send_headers, query if _hop == 0 else "", body_bytes if _hop == 0 else None,
                           deadline, max_bytes, transport)
        if isinstance(outcome, str):  # a redirect Location
            if method != "GET":
                raise HttpToolError("redirect_blocked", "The server redirected this request, which is only followed for GET requests.")
            current = urljoin(f"{target.scheme}://{target.host}{target.path_and_query}", outcome)
            continue
        return outcome
    raise HttpToolError("too_many_redirects", "The server redirected too many times.")


def _one_hop(method, target: Target, addresses, headers, extra_query, body, deadline, max_bytes, transport):
    last: Exception | None = None
    for address in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HttpToolError("timeout", "The request took too long.")
        try:
            return _request_address(method, target, address, headers, extra_query, body, remaining, deadline, max_bytes, transport)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last = exc
    if isinstance(last, httpx.ConnectTimeout):
        raise HttpToolError("timeout", "The request took too long.")
    raise HttpToolError("connect_failed", "Could not connect to the server.")


def _request_address(method, target: Target, address, headers, extra_query, body, remaining, deadline, max_bytes, transport):
    host_for_url = f"[{address}]" if ":" in address else address
    default_port = 443 if target.scheme == "https" else 80
    path, _, query = target.path_and_query.partition("?")
    query = "&".join(part for part in (query, extra_query) if part)
    url = urlunsplit((target.scheme, f"{host_for_url}:{target.port}", path, query, ""))
    send = {"Accept": "application/json, text/plain;q=0.9, */*;q=0.5", "Accept-Encoding": "gzip, deflate", **headers}
    send["User-Agent"] = USER_AGENT
    send["Host"] = target.host if target.port == default_port else f"{target.host}:{target.port}"
    if body is not None:
        send["Content-Type"] = "application/json"
    extensions = {"sni_hostname": target.host} if target.scheme == "https" else {}
    client = httpx.Client(timeout=httpx.Timeout(remaining), follow_redirects=False, trust_env=False, transport=transport, verify=True)
    try:
        try:
            with client.stream(method, url, headers=send, content=body, extensions=extensions) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise HttpToolError("bad_redirect", "The server sent an invalid redirect.")
                    return location
                content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                chunks, total, truncated = [], 0, False
                if _is_text(content_type) or not content_type:
                    for chunk in response.iter_bytes():  # decoded bytes: a compression bomb is capped too
                        room = max_bytes - total
                        if len(chunk) > room:
                            chunks.append(chunk[:room])
                            truncated = True
                            break
                        chunks.append(chunk)
                        total += len(chunk)
                        if time.monotonic() > deadline:
                            raise HttpToolError("timeout", "The request took too long.")
                raw = b"".join(chunks)
                text = raw.decode(response.charset_encoding or "utf-8", errors="replace") if raw else ""
                if content_type and not _is_text(content_type):
                    text = f"(non-text response of type {content_type or 'unknown'} not shown)"
                return HttpResult(response.status_code, content_type, text, truncated, f"{target.scheme}://{target.host}{target.path_and_query}")
        except httpx.TimeoutException:
            raise HttpToolError("timeout", "The request took too long.") from None
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise
        except httpx.HTTPError as exc:
            logger.info("Tool request failed: %s", type(exc).__name__)
            raise HttpToolError("request_failed", "The request could not be completed.") from None
    finally:
        client.close()
