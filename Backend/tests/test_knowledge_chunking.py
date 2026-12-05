import pytest

from app.services.knowledge.chunking import normalize_text, split_text


def test_empty_and_whitespace_give_no_chunks():
    assert split_text("") == []
    assert split_text("  \n\n \t ") == []


def test_short_text_is_one_chunk():
    assert split_text("Hello world.", 1000, 100) == ["Hello world."]


def test_chunks_respect_size_and_cover_all_words():
    words = [f"word{i}" for i in range(2000)]
    text = " ".join(words)
    chunks = split_text(text, chunk_size=300, overlap=50)
    assert len(chunks) > 5
    assert all(len(chunk) <= 300 for chunk in chunks)
    joined = " ".join(chunks)
    assert all(word in joined for word in words)


def test_overlap_repeats_text_between_neighbours():
    text = " ".join(f"alpha{i}" for i in range(400))
    chunks = split_text(text, chunk_size=200, overlap=60)
    for previous, following in zip(chunks, chunks[1:]):
        tail_words = previous.split()[-2:]
        assert any(word in following for word in tail_words)


def test_no_overlap_when_zero():
    text = " ".join(f"w{i}" for i in range(300))
    chunks = split_text(text, chunk_size=100, overlap=0)
    seen = [word for chunk in chunks for word in chunk.split()]
    assert len(seen) == len(set(seen))


def test_prefers_paragraph_boundaries():
    paragraph_a = "First paragraph about refunds. " * 8
    paragraph_b = "Second paragraph about shipping. " * 8
    chunks = split_text(paragraph_a.strip() + "\n\n" + paragraph_b.strip(), chunk_size=300, overlap=0)
    assert len(chunks) == 2
    assert chunks[0].startswith("First") and "Second" not in chunks[0]
    assert chunks[1].startswith("Second")


def test_hindi_sentences_split_on_danda():
    sentence = "यह एक परीक्षण वाक्य है। "
    chunks = split_text(sentence * 40, chunk_size=120, overlap=0)
    assert len(chunks) > 3
    assert all(len(chunk) <= 120 for chunk in chunks)
    assert all(chunk.endswith("।") for chunk in chunks)


def test_a_token_longer_than_the_chunk_is_hard_cut():
    chunks = split_text("x" * 1000, chunk_size=100, overlap=10)
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert "".join(chunks).count("x") >= 1000


def test_normalize_removes_control_chars_and_collapses_whitespace():
    assert normalize_text("a\x00b\r\n\r\n\r\n\r\nc   d e") == "ab\n\nc d e"


@pytest.mark.parametrize("size,overlap", [(0, 0), (100, 100), (100, -1)])
def test_invalid_parameters_are_rejected(size, overlap):
    with pytest.raises(ValueError):
        split_text("text", size, overlap)
