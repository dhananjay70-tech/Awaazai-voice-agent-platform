import pytest

from app.core.errors import InvalidFileError, UnsupportedFileError
from app.services.knowledge.extract import clean_filename, extract_file_text, html_to_text
from tests.knowledge_fakes import make_pdf

LIMITS = {"max_pdf_pages": 10, "max_chars": 100_000}


def test_txt_utf8_and_hindi():
    kind, text = extract_file_text("notes.txt", "नमस्ते दुनिया\nHello".encode(), **LIMITS)
    assert kind == "txt" and "नमस्ते" in text and "Hello" in text


def test_txt_windows_1252_fallback():
    _, text = extract_file_text("a.txt", "café".encode("cp1252"), **LIMITS)
    assert text == "café"


def test_txt_utf16_with_bom():
    _, text = extract_file_text("a.txt", "hello utf16".encode("utf-16"), **LIMITS)
    assert text == "hello utf16"


def test_csv_rows_become_labelled_lines():
    kind, text = extract_file_text("prices.csv", b"item,price\nCoffee,3\nTea,2\n", **LIMITS)
    assert kind == "csv"
    assert text.splitlines() == ["item: Coffee; price: 3", "item: Tea; price: 2"]


def test_csv_semicolon_delimiter_and_blank_rows():
    _, text = extract_file_text("p.csv", b"name;city\nAsha;Pune\n\n;\nRavi;Delhi\n", **LIMITS)
    assert text.splitlines() == ["name: Asha; city: Pune", "name: Ravi; city: Delhi"]


def test_pdf_text_is_extracted():
    kind, text = extract_file_text("policy.pdf", make_pdf("Refunds are accepted within 30 days"), **LIMITS)
    assert kind == "pdf" and "Refunds are accepted within 30 days" in text


def test_extension_is_checked():
    with pytest.raises(UnsupportedFileError):
        extract_file_text("evil.exe", b"MZ....", **LIMITS)
    with pytest.raises(UnsupportedFileError):
        extract_file_text("noextension", b"hello", **LIMITS)
    with pytest.raises(UnsupportedFileError):
        extract_file_text("doc.docx", b"PK\x03\x04", **LIMITS)


def test_content_must_match_the_extension():
    with pytest.raises(InvalidFileError):
        extract_file_text("fake.pdf", b"just some text, not a pdf", **LIMITS)
    with pytest.raises(InvalidFileError):
        extract_file_text("fake.txt", make_pdf("hi"), **LIMITS)
    with pytest.raises(InvalidFileError):
        extract_file_text("fake.txt", b"MZ\x90\x00\x03\x00\x00\x00", **LIMITS)
    with pytest.raises(InvalidFileError):
        extract_file_text("fake.csv", b"a,b\n\x00\x01\x02\x03,\x04\n", **LIMITS)


def test_empty_and_textless_files_are_rejected():
    with pytest.raises(InvalidFileError):
        extract_file_text("a.txt", b"", **LIMITS)
    with pytest.raises(InvalidFileError):
        extract_file_text("a.txt", b"  \n\t  ", **LIMITS)
    with pytest.raises(InvalidFileError, match="Scanned"):
        extract_file_text("blank.pdf", make_pdf(""), **LIMITS)


def test_corrupt_pdf_is_rejected_cleanly():
    with pytest.raises(InvalidFileError):
        extract_file_text("broken.pdf", b"%PDF-1.4\nthis is not really a pdf\n%%EOF", **LIMITS)


def test_too_much_text_is_rejected():
    with pytest.raises(InvalidFileError, match="too much text"):
        extract_file_text("big.txt", b"word " * 50, max_pdf_pages=10, max_chars=100)


def test_filename_is_sanitised_for_display():
    assert clean_filename("../../etc/passwd") == "passwd"
    assert clean_filename("C:\\Users\\me\\report.pdf") == "report.pdf"
    assert clean_filename("bad\x00name\n.txt") == "badname.txt"
    assert len(clean_filename("a" * 400 + ".txt")) == 255
    assert clean_filename(None) == ""


def test_html_drops_scripts_navigation_and_keeps_title():
    html = (
        "<html><head><title> My  Shop </title><style>p{}</style></head><body><nav>Home | Cart</nav>"
        "<script>steal()</script><h1>Prices</h1><p>Coffee &amp; tea</p><footer>c 2026</footer></body></html>"
    )
    title, text = html_to_text(html, 10_000)
    assert title == "My Shop"
    assert "Prices" in text and "Coffee & tea" in text
    assert "steal" not in text and "Home | Cart" not in text and "c 2026" not in text


def test_html_without_text_is_rejected():
    with pytest.raises(InvalidFileError):
        html_to_text("<html><body><script>app()</script></body></html>", 1000)
