"""SSRF protection: nothing here touches the real network (fake resolver and fake HTTP transport)."""

import gzip

import httpx
import pytest

from app.core.errors import UnsafeUrlError, WebsiteFetchError
from app.services.knowledge.safe_fetch import is_public_address, parse_url, resolve_public
from tests.knowledge_fakes import PUBLIC_IP, html_page, make_fetcher, public_resolver


@pytest.mark.parametrize(
    "address,expected",
    [
        ("8.8.8.8", True),
        (PUBLIC_IP, True),
        ("2606:4700:4700::1111", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("172.16.0.1", False),
        ("192.168.1.1", False),
        ("169.254.169.254", False),  # cloud metadata
        ("100.64.0.1", False),  # carrier-grade NAT
        ("0.0.0.0", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),  # IPv4-mapped loopback
        ("::ffff:10.0.0.1", False),
        ("not-an-ip", False),
    ],
)
def test_is_public_address(address, expected):
    assert is_public_address(address) is expected


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/x",
        "gopher://example.com",
        "javascript:alert(1)",
        "http://user:pass@example.com/",
        "http://example.com@evil.com/",
        "http://localhost/",
        "http://LOCALHOST:80/admin",
        "http://foo.localhost/",
        "http://printer.local/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://intranet/",
        "http://127.0.0.1/",
        "http://127.1/",
        "http://2130706433/",
        "http://0x7f.0.0.1/",
        "http://017700000001/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.0.10/",
        "http://example.com:22/",
        "http://example.com:8080/",
        "https://example.com:6379/",
        "",
        "   ",
        "http://",
        "http://exa mple.com/",
        "http://example.com/" + "a" * 3000,
    ],
)
def test_unsafe_urls_are_rejected_before_any_request(url):
    with pytest.raises(UnsafeUrlError):
        parse_url(url)


@pytest.mark.parametrize("url", ["https://example.com/pricing?plan=pro", "http://docs.example.org/a/b", "https://bücher.example/"])
def test_normal_urls_are_accepted(url):
    assert parse_url(url).host


@pytest.mark.parametrize("host", ["internal.example.com", "metadata.example.com", "v6loop.example.com", "mapped.example.com"])
def test_names_resolving_to_internal_addresses_are_rejected(host):
    with pytest.raises(UnsafeUrlError):
        resolve_public(parse_url(f"https://{host}/"), public_resolver)


def test_dns_answer_mixing_public_and_internal_is_rejected():
    with pytest.raises(UnsafeUrlError):
        resolve_public(parse_url("https://rebind.example.com/"), public_resolver)


def test_decimal_ip_is_caught_after_resolution():
    # "2130706433" is 127.0.0.1; a system resolver may expand it, so the resolved address is what counts.
    with pytest.raises(UnsafeUrlError):
        resolve_public(parse_url("http://2130706433.example.net/"), lambda host, port: ["127.0.0.1"])


def test_fetch_success_connects_to_the_validated_address_with_host_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"], seen["host"] = str(request.url), request.headers["host"]
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=html_page())

    page = make_fetcher(handler).fetch("https://shop.example.com/pricing?x=1")
    assert "Pro plan" in page.body
    assert seen["url"].startswith(f"https://{PUBLIC_IP}/pricing?x=1")  # pinned to the checked address
    assert seen["host"] == "shop.example.com"
    assert page.final_url == "https://shop.example.com/pricing?x=1"


def test_redirect_to_internal_address_is_blocked():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})

    with pytest.raises(UnsafeUrlError):
        make_fetcher(handler).fetch("https://example.com/")


def test_redirect_to_internal_hostname_is_blocked():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://internal.example.com/secret"})

    with pytest.raises(UnsafeUrlError):
        make_fetcher(handler).fetch("https://example.com/")


def test_redirect_to_non_http_scheme_is_blocked():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "file:///etc/passwd"})

    with pytest.raises(UnsafeUrlError):
        make_fetcher(handler).fetch("https://example.com/")


def test_safe_redirect_is_followed_and_relative_locations_work():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/old":
            return httpx.Response(301, headers={"location": "/new"})
        return httpx.Response(200, headers={"content-type": "text/html"}, content=html_page())

    page = make_fetcher(handler).fetch("https://example.com/old")
    assert page.final_url == "https://example.com/new"


def test_redirect_loop_is_cut_off():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://example.com/again"})

    with pytest.raises(WebsiteFetchError, match="too many times"):
        make_fetcher(handler, max_redirects=3).fetch("https://example.com/")


def test_non_text_content_types_are_refused():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/zip"}, content=b"PK")

    with pytest.raises(WebsiteFetchError, match="Only web pages"):
        make_fetcher(handler).fetch("https://example.com/file.zip")


def test_http_errors_become_safe_messages():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, content=b"secret internal stack trace")

    with pytest.raises(WebsiteFetchError) as caught:
        make_fetcher(handler).fetch("https://example.com/missing")
    assert "404" in caught.value.message and "secret" not in caught.value.message


def test_oversized_declared_length_is_refused():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html", "content-length": "999999"}, content=b"x")

    with pytest.raises(WebsiteFetchError, match="too large"):
        make_fetcher(handler, max_bytes=1000).fetch("https://example.com/")


def test_oversized_body_without_length_is_cut_off():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html"}, content=b"a" * 5000)

    with pytest.raises(WebsiteFetchError, match="too large"):
        make_fetcher(handler, max_bytes=1000).fetch("https://example.com/")


def test_compression_bomb_is_capped_after_decompression():
    bomb = gzip.compress(b"a" * 5_000_000)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "text/html", "content-encoding": "gzip"}, content=bomb)

    assert len(bomb) < 10_000
    with pytest.raises(WebsiteFetchError, match="too large"):
        make_fetcher(handler, max_bytes=100_000).fetch("https://example.com/")


def test_connection_failure_is_a_safe_error():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom: 10.0.0.1 refused")

    with pytest.raises(WebsiteFetchError) as caught:
        make_fetcher(handler).fetch("https://example.com/")
    assert "10.0.0.1" not in caught.value.message


def test_unresolvable_host_is_a_safe_error():
    fetcher = make_fetcher(lambda request: httpx.Response(200))
    fetcher._resolver = lambda host, port: []
    with pytest.raises(WebsiteFetchError):
        fetcher.fetch("https://nowhere.example.com/")
