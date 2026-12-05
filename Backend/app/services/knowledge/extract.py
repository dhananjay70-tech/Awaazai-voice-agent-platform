"""Validate uploads and turn PDF / TXT / CSV / HTML into plain text.

Uploads are checked by their CONTENT (a PDF must start with %PDF-, text must decode and contain no binary bytes),
never by the client-supplied Content-Type, and the file name is only used for display.
"""

import csv
import io
import logging
import re
from html.parser import HTMLParser

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.core.errors import InvalidFileError, UnsupportedFileError
from app.services.knowledge.chunking import normalize_text

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".pdf": "application/pdf", ".txt": "text/plain", ".csv": "text/csv"}


def clean_filename(raw: str | None) -> str:
    """A display-safe file name: no directories, no control characters, at most 255 characters."""
    name = (raw or "").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    return name[:255]


def file_extension(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot > 0 else ""


def detect_type(filename: str, data: bytes) -> str:
    """Return 'pdf', 'txt' or 'csv' after checking the extension AND the content, or raise."""
    extension = file_extension(filename)
    if extension not in ALLOWED_EXTENSIONS:
        raise UnsupportedFileError()
    if not data:
        raise InvalidFileError("The file is empty.")
    if extension == ".pdf":
        if b"%PDF-" not in data[:1024]:
            raise InvalidFileError("This file is not a valid PDF.")
        return "pdf"
    if data.startswith(b"%PDF-") or data.startswith(b"PK\x03\x04") or data.startswith(b"MZ") or data[:4] == b"\x7fELF":
        raise InvalidFileError("The file content does not match a text or CSV file.")
    return extension[1:]


def decode_text(data: bytes) -> str:
    """Decode text bytes (UTF-8, UTF-16 with BOM, or Windows-1252) and refuse binary content."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            raise InvalidFileError("The text file could not be decoded.") from None
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = data.decode("cp1252")
            except UnicodeDecodeError:
                raise InvalidFileError("The text file could not be decoded.") from None
    if "\x00" in text:
        raise InvalidFileError("The file looks like a binary file, not text.")
    controls = sum(1 for ch in text if ch < " " and ch not in "\n\r\t\f")
    if text and controls / len(text) > 0.01:
        raise InvalidFileError("The file looks like a binary file, not text.")
    return text


def csv_to_text(text: str) -> str:
    """One line per row, 'header: value; header: value', so each row stays readable and searchable on its own."""
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = [row for row in csv.reader(io.StringIO(text), dialect) if any(cell.strip() for cell in row)]
    except csv.Error:
        raise InvalidFileError("The CSV file could not be parsed.") from None
    if not rows:
        return ""
    header = [cell.strip() for cell in rows[0]]
    has_header = len(rows) > 1 and all(header) and len(set(header)) == len(header)
    body = rows[1:] if has_header else rows
    lines: list[str] = []
    for row in body:
        if has_header:
            pairs = [f"{header[i] if i < len(header) else f'column {i + 1}'}: {cell.strip()}" for i, cell in enumerate(row) if cell.strip()]
            lines.append("; ".join(pairs))
        else:
            lines.append("; ".join(cell.strip() for cell in row if cell.strip()))
    return "\n".join(line for line in lines if line)


def pdf_to_text(data: bytes, max_pages: int) -> str:
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    raise InvalidFileError("This PDF is password protected.")
            except InvalidFileError:
                raise
            except Exception:  # noqa: BLE001 - pypdf raises several types for unsupported encryption
                raise InvalidFileError("This PDF is password protected.") from None
        if len(reader.pages) > max_pages:
            raise InvalidFileError(f"This PDF has too many pages (the limit is {max_pages}).")
        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
    except InvalidFileError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, RecursionError, OSError):
        raise InvalidFileError("This PDF could not be read. It may be damaged.") from None
    return "\n\n".join(pages)


def extract_file_text(filename: str, data: bytes, *, max_pdf_pages: int, max_chars: int) -> tuple[str, str]:
    """Validate an upload and return (file_type, clean_text). Raises an AppError the API can show as-is."""
    file_type = detect_type(filename, data)
    if file_type == "pdf":
        text = pdf_to_text(data, max_pdf_pages)
    elif file_type == "csv":
        text = csv_to_text(decode_text(data))
    else:
        text = decode_text(data)
    text = normalize_text(text)
    if not text:
        message = (
            "No text could be extracted from this PDF. Scanned or image-only PDFs are not supported."
            if file_type == "pdf"
            else "The file contains no text."
        )
        raise InvalidFileError(message)
    if len(text) > max_chars:
        raise InvalidFileError(f"The file has too much text (the limit is {max_chars:,} characters).")
    return file_type, text


# ---------------------------------------------------------------------------- HTML

_SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head", "iframe", "canvas", "form", "nav", "footer", "aside"}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "br", "li", "ul", "ol", "tr", "table", "blockquote", "pre",
    "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd", "figcaption", "hr",
}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "title":
            self._in_title = True
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip_depth:
            self.parts.append(data)


def html_to_text(html: str, max_chars: int) -> tuple[str, str]:
    """Return (title, readable_text) from an HTML page. Scripts, styles, navigation and forms are dropped."""
    extractor = _TextExtractor()
    try:
        extractor.feed(html)
        extractor.close()
    except Exception:  # noqa: BLE001 - html.parser can fail on pathological markup; treat as unreadable
        raise InvalidFileError("The page could not be parsed.") from None
    text = normalize_text("".join(extractor.parts))
    title = " ".join(extractor.title.split())[:200]
    if not text:
        raise InvalidFileError("No readable text was found on this page. Pages built entirely with JavaScript are not supported.")
    if len(text) > max_chars:
        text = text[:max_chars]
    return title, text
