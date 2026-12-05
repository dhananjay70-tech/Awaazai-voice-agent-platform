"""Test doubles for the knowledge base.

FakeEmbedder replaces ONLY the network call to Gemini so the suite runs offline and deterministically. It is a
simple hashed bag-of-words vector, so texts sharing words are more similar than texts that do not, which is enough
to test ranking, thresholds and isolation. It is never used outside tests; real embeddings were verified separately
against the live Gemini API (see the integration test in test_knowledge_integration.py).
"""

import hashlib
import math
import re
from collections.abc import Sequence

import httpx

from app.models.knowledge import EMBEDDING_DIM
from app.services.knowledge.safe_fetch import SafeFetcher


def _vector(text: str) -> list[float]:
    vector = [0.0] * EMBEDDING_DIM
    for word in re.findall(r"\w+", text.lower()):
        bucket = int(hashlib.md5(word.encode()).hexdigest(), 16) % EMBEDDING_DIM
        vector[bucket] += 1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


class FakeEmbedder:
    model = "fake-embedding"
    configured = True

    def __init__(self) -> None:
        self.document_calls: list[list[str]] = []
        self.query_calls: list[str] = []
        self.fail_with: Exception | None = None

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.fail_with is not None:
            raise self.fail_with
        self.document_calls.append(list(texts))
        return [_vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        if self.fail_with is not None:
            raise self.fail_with
        self.query_calls.append(text)
        return _vector(text)


PUBLIC_IP = "93.184.216.34"


def public_resolver(host: str, port: int) -> list[str]:
    """Every name resolves to a public address, except names that must look internal."""
    table = {
        "internal.example.com": ["10.0.0.5"],
        "rebind.example.com": [PUBLIC_IP, "127.0.0.1"],
        "metadata.example.com": ["169.254.169.254"],
        "v6loop.example.com": ["::1"],
        "mapped.example.com": ["::ffff:127.0.0.1"],
    }
    return table.get(host, [PUBLIC_IP])


def make_fetcher(handler, **kwargs) -> SafeFetcher:
    return SafeFetcher(resolver=public_resolver, transport=httpx.MockTransport(handler), **kwargs)


def html_page(title: str = "Acme Pricing", body: str = "<p>The Pro plan costs 49 dollars per month.</p>") -> bytes:
    return f"<html><head><title>{title}</title><script>alert('x')</script></head><body><nav>Menu</nav>{body}</body></html>".encode()


def make_pdf(text: str) -> bytes:
    """A minimal valid single-page PDF containing `text` (Helvetica), built by hand so no PDF writer is needed."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode() + b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
