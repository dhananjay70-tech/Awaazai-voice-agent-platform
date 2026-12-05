"""Fetch a web page for ingestion without letting a user reach internal systems (SSRF protection).

Defences, in order:
  1. Only http/https, no credentials in the URL, only the standard ports 80/443, no obvious internal host names.
  2. The host name is resolved here and EVERY address must be a public (globally routable) one. Loopback, private
     (10/8, 172.16/12, 192.168/16, fc00::/7), link-local (169.254/16, which includes cloud metadata endpoints),
     CGNAT, multicast, reserved and unspecified addresses are refused, including IPv4-mapped IPv6 forms.
  3. The connection is made to the address we validated (pinned), with the original Host header and TLS name, so a
     second DNS answer ("DNS rebinding") cannot swap in an internal address between the check and the connection.
  4. Redirects are followed manually (a few at most) and every hop goes through steps 1-3 again.
  5. Environment proxies are ignored, the body size is capped (after decompression), the time is capped, and only
     HTML / plain-text content types are accepted.
"""

import dataclasses
import ipaddress
import logging
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.core.errors import UnsafeUrlError, WebsiteFetchError

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2048
ALLOWED_PORTS = {80, 443}
USER_AGENT = "AwaazAI-KnowledgeBot/1.0 (+website ingestion for the account owner)"
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".localdomain", ".home", ".lan", ".corp", ".intranet", ".private")
_BLOCKED_NAMES = {"localhost", "metadata", "metadata.google.internal"}
_TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")

# resolver(host, port) -> list of address strings. Injectable so tests never touch real DNS.
Resolver = Callable[[str, int], list[str]]


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise WebsiteFetchError("The website's address could not be found.") from None
    except UnicodeError:
        raise UnsafeUrlError("This URL's host name is not valid.") from None
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


def is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip.sixtofour is not None:
            ip = ip.sixtofour
        elif ip.teredo is not None:
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_loopback or ip.is_link_local or ip.is_private)


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str  # ASCII (IDNA) host name, lower-case
    port: int
    path_and_query: str


def parse_url(url: str) -> Target:
    """Syntactic checks only (no DNS). Raises UnsafeUrlError."""
    url = (url or "").strip()
    if not url or len(url) > MAX_URL_LENGTH or any(ch <= " " or ch == "\x7f" for ch in url):
        raise UnsafeUrlError("Enter a valid web address.")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UnsafeUrlError("Enter a valid web address.") from None
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrlError("Only http:// and https:// addresses are supported.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise UnsafeUrlError("Web addresses containing a user name or password are not allowed.")
    host = parts.hostname
    if not host:
        raise UnsafeUrlError("Enter a valid web address.")
    try:
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise UnsafeUrlError("This URL's host name is not valid.") from None
    port = port or (443 if parts.scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise UnsafeUrlError("Only the standard web ports (80 and 443) are allowed.")
    last_label = host.rsplit(".", 1)[-1]
    if (last_label.isdigit() or last_label.startswith("0x")) and not _is_ip_literal(host):
        # Legacy shorthand IPs such as 127.1, 2130706433 or 0x7f.0.0.1: no real domain ends in a number.
        raise UnsafeUrlError("Enter the website's domain name, not a numeric address.")
    single_label = "." not in host and not _is_ip_literal(host)
    if host in _BLOCKED_NAMES or host.endswith(_BLOCKED_SUFFIXES) or single_label:
        raise UnsafeUrlError("Internal or local addresses are not allowed.")
    if _is_ip_literal(host) and not is_public_address(host):
        raise UnsafeUrlError("Internal or private network addresses are not allowed.")
    path = parts.path or "/"
    return Target(parts.scheme, host, port, path + (f"?{parts.query}" if parts.query else ""))


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def resolve_public(target: Target, resolver: Resolver) -> list[str]:
    """Resolve the host and require every address to be public. Returns the addresses to connect to."""
    if _is_ip_literal(target.host):
        return [target.host.strip("[]")]
    addresses = resolver(target.host, target.port)
    if not addresses:
        raise WebsiteFetchError("The website's address could not be found.")
    if not all(is_public_address(address) for address in addresses):
        # Any internal answer poisons the whole name: refuse rather than hoping we pick the public one.
        raise UnsafeUrlError("This address points to an internal or private network, which is not allowed.")
    return addresses


def validate_public_url(url: str, resolver: Resolver = system_resolver) -> Target:
    """Full pre-flight check used when a website is added: syntax + DNS + public addresses."""
    target = parse_url(url)
    resolve_public(target, resolver)
    return target


@dataclass(frozen=True)
class FetchedPage:
    final_url: str
    content_type: str
    body: str
    size_bytes: int


class SafeFetcher:
    def __init__(
        self,
        *,
        timeout_seconds: float = 10.0,
        max_bytes: int = 5 * 1024 * 1024,
        max_redirects: int = 3,
        resolver: Resolver = system_resolver,
        transport: httpx.BaseTransport | None = None,  # tests inject a fake transport; production uses the network
    ) -> None:
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._resolver = resolver
        self._transport = transport

    def check(self, url: str) -> Target:
        """Pre-flight validation (syntax + DNS + public addresses) with this fetcher's resolver."""
        target = parse_url(url)
        resolve_public(target, self._resolver)
        return target

    def fetch(self, url: str) -> FetchedPage:
        deadline = time.monotonic() + self._timeout
        current = url
        for hop in range(self._max_redirects + 1):
            target = parse_url(current)
            addresses = resolve_public(target, self._resolver)
            response_info = self._request(target, addresses, deadline)
            if isinstance(response_info, str):  # a redirect Location
                current = urljoin(f"{target.scheme}://{target.host}{target.path_and_query}", response_info)
                continue
            return dataclasses.replace(response_info, final_url=f"{target.scheme}://{target.host}{target.path_and_query}")
        raise WebsiteFetchError("The website redirected too many times.")

    # ------------------------------------------------------------------ one hop

    def _request(self, target: Target, addresses: list[str], deadline: float):
        last_error: Exception | None = None
        for address in addresses:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WebsiteFetchError("The website took too long to respond.")
            try:
                return self._request_address(target, address, remaining, deadline)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                last_error = exc  # try the next validated address
        if isinstance(last_error, httpx.ConnectTimeout):
            raise WebsiteFetchError("The website took too long to respond.")
        raise WebsiteFetchError("Could not connect to the website.")

    def _request_address(self, target: Target, address: str, remaining: float, deadline: float):
        host_for_url = f"[{address}]" if ":" in address else address
        default_port = 443 if target.scheme == "https" else 80
        url = urlunsplit((target.scheme, f"{host_for_url}:{target.port}", target.path_and_query.split("?")[0], target.path_and_query.partition("?")[2], ""))
        headers = {
            "Host": target.host if target.port == default_port else f"{target.host}:{target.port}",
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
            "Accept-Encoding": "gzip, deflate",
        }
        extensions = {"sni_hostname": target.host} if target.scheme == "https" else {}
        client = httpx.Client(
            timeout=httpx.Timeout(min(remaining, self._timeout)),
            follow_redirects=False,
            trust_env=False,  # never use proxy settings from the environment
            transport=self._transport,
            verify=True,
        )
        try:
            try:
                with client.stream("GET", url, headers=headers, extensions=extensions) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise WebsiteFetchError("The website sent an invalid redirect.")
                        return location
                    if response.status_code >= 400:
                        raise WebsiteFetchError(f"The website answered with an error (HTTP {response.status_code}).")
                    if response.status_code != 200:
                        raise WebsiteFetchError(f"The website returned an unexpected response (HTTP {response.status_code}).")
                    content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    if content_type not in _TEXT_TYPES:
                        raise WebsiteFetchError("Only web pages (HTML) and plain text can be added, not other file types.")
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > self._max_bytes:
                        raise WebsiteFetchError("The page is too large.")
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_bytes():  # decoded bytes: a compression bomb is capped too
                        total += len(chunk)
                        if total > self._max_bytes:
                            raise WebsiteFetchError("The page is too large.")
                        if time.monotonic() > deadline:
                            raise WebsiteFetchError("The website took too long to respond.")
                        chunks.append(chunk)
                    raw = b"".join(chunks)
                    encoding = response.charset_encoding or "utf-8"
            except httpx.TimeoutException:
                raise WebsiteFetchError("The website took too long to respond.") from None
            except (httpx.ConnectError, httpx.ConnectTimeout):
                raise
            except httpx.HTTPError as exc:
                logger.info("Website fetch failed: %s", type(exc).__name__)
                raise WebsiteFetchError("The website could not be fetched.") from None
        finally:
            client.close()
        try:
            body = raw.decode(encoding, errors="replace")
        except LookupError:
            body = raw.decode("utf-8", errors="replace")
        return FetchedPage("", content_type, body, len(raw))  # fetch() fills in final_url
