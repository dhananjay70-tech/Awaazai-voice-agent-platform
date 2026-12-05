"""Split extracted text into overlapping chunks for embedding.

Splits at the largest natural boundary that fits (paragraph, line, Hindi/English sentence end, word) so a chunk
rarely ends mid-sentence, then packs the pieces up to `chunk_size` characters. Consecutive chunks share up to
`overlap` characters (cut at a word boundary) so an answer that straddles a boundary is still retrievable.
"""

import re

# Largest boundary first. "।" is the Devanagari full stop, so Hindi text splits at sentence ends too.
_SEPARATORS = ("\n\n", "\n", "। ", "।", ". ", "? ", "! ", "; ", ", ", " ")

_BLANK_RUN = re.compile(r"\n[ \t]*\n(?:[ \t]*\n)+")
_SPACE_RUN = re.compile(r"[ \t\f\v ]+")


def normalize_text(text: str) -> str:
    """Tidy whitespace without losing paragraph structure; drop NULs and other control characters."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or ch >= " " and ch != "\x7f")
    text = _SPACE_RUN.sub(" ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return _BLANK_RUN.sub("\n\n", text).strip()


def _split_keep(text: str, separator: str) -> list[str]:
    """Split on `separator`, keeping it at the end of each piece so '".join(pieces) == text'."""
    parts = text.split(separator)
    return [part + separator for part in parts[:-1]] + [parts[-1]]


def _pieces(text: str, size: int, separators: tuple[str, ...]) -> list[str]:
    """Recursively cut `text` into pieces that are each at most `size` characters."""
    if len(text) <= size:
        return [text]
    for index, separator in enumerate(separators):
        if separator in text:
            out: list[str] = []
            for part in _split_keep(text, separator):
                if len(part) <= size:
                    out.append(part)
                else:
                    out.extend(_pieces(part, size, separators[index + 1 :]))
            return out
    # No separator at all (one very long token): hard cut.
    return [text[i : i + size] for i in range(0, len(text), size)]


def _overlap_tail(chunk: str, overlap: int) -> str:
    if overlap <= 0 or len(chunk) <= overlap:
        return ""
    tail = chunk[-overlap:]
    boundary = tail.find(" ")
    if 0 <= boundary < len(tail) - 1:
        tail = tail[boundary + 1 :]  # start at a word boundary, not mid-word
    return tail


_MARKDOWN_HEADING = re.compile(r"^#{1,6}\s+(\S.{0,118})$")
_CAPS_HEADING = re.compile(r"^[A-Z][A-Z0-9 &/,\-]{2,60}$")


def find_headings(text: str) -> list[tuple[int, str]]:
    """(offset, title) for each heading-like line: markdown '#' lines, and short ALL-CAPS lines such as EDUCATION."""
    found, offset = [], 0
    for line in text.split("\n"):
        stripped = line.strip()
        markdown = _MARKDOWN_HEADING.match(stripped)
        if markdown:
            found.append((offset, markdown.group(1).strip()))
        elif _CAPS_HEADING.match(stripped) and sum(ch.isalpha() for ch in stripped) >= 3:
            found.append((offset, stripped.title() if len(stripped) > 3 else stripped))
        offset += len(line) + 1
    return found


def split_with_sections(text: str, chunk_size: int = 1000, overlap: int = 150) -> list[tuple[str, str | None]]:
    """Like split_text, but pairs every chunk with the heading(s) it covers (None when the text has no headings)."""
    text = normalize_text(text)
    chunks = split_text(text, chunk_size, overlap)
    headings = find_headings(text)
    result, cursor = [], 0
    for chunk in chunks:
        start = text.find(chunk[:60], cursor)
        if start < 0:
            start = cursor
        cursor = max(cursor, start)
        end = start + len(chunk)
        before = [title for position, title in headings if position <= start][-1:]  # the heading this chunk continues under
        inside = [title for position, title in headings if start < position < end]  # headings that start inside it
        titles = list(dict.fromkeys(before + inside))
        result.append((chunk, " / ".join(titles)[:200] if titles else None))
    return result


def split_text(text: str, chunk_size: int = 1000, overlap: int = 150) -> list[str]:
    """Return the chunks of `text` (already-normalised or not); empty or whitespace-only text gives []."""
    if chunk_size < 1:
        raise ValueError("chunk_size must be positive")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be >= 0 and smaller than chunk_size")
    text = normalize_text(text)
    if not text:
        return []

    chunks: list[str] = []
    current = ""
    for piece in _pieces(text, chunk_size, _SEPARATORS):
        if len(current) + len(piece) <= chunk_size:
            current += piece
            continue
        if current.strip():
            chunks.append(current.strip())
        carried = _overlap_tail(current, overlap)
        current = carried + piece if len(carried) + len(piece) <= chunk_size else piece
    if current.strip():
        chunks.append(current.strip())
    return chunks
