"""5B: heading-aware chunking and knowledge file reading."""

import pytest

from app.services.chunking import chunk_document, split_sections
from app.services.knowledge_files import KnowledgeFileError, detect_format, read_knowledge_file

DOC = """# Acme Services

Intro paragraph about Acme.

## Pricing

Plans start at 400 a month.

### Discounts

Schools get 20% off.

```
# not a heading inside code
```

## FAQ

Q: Do you offer support?
A: Yes, by email.
"""


def test_sections_follow_the_heading_tree_and_ignore_code_fences():
    sections = split_sections(DOC, "markdown")
    assert [s.headings for s in sections] == [
        ("Acme Services",),
        ("Acme Services", "Pricing"),
        ("Acme Services", "Pricing", "Discounts"),
        ("Acme Services", "FAQ"),
    ]
    assert "# not a heading inside code" in sections[2].body


def test_chunks_carry_heading_paths_and_embed_text_adds_the_title():
    chunks = chunk_document(DOC, "markdown", max_chars=300, overlap=30)
    assert [c.heading for c in chunks] == [
        "Acme Services",
        "Acme Services > Pricing",
        "Acme Services > Pricing > Discounts",
        "Acme Services > FAQ",
    ]
    assert [c.ordinal for c in chunks] == [0, 1, 2, 3]
    assert chunks[1].embed_text("Price list") == (
        "Price list\nAcme Services > Pricing\nPlans start at 400 a month."
    )


def test_long_sections_split_by_paragraph_with_overlap_and_stay_under_the_limit():
    paragraphs = [f"Paragraph {n} " + "word " * 40 for n in range(8)]
    text = "# Long\n\n" + "\n\n".join(paragraphs)
    chunks = chunk_document(text, "markdown", max_chars=500, overlap=60)
    assert len(chunks) > 2
    assert all(len(c.text) <= 500 for c in chunks)
    assert all(c.heading == "Long" for c in chunks)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        carried = current.text.split("\n\n")[0]
        assert previous.text.endswith(carried)  # the overlap is the previous chunk's tail
    joined = " ".join(c.text for c in chunks)
    assert all(f"Paragraph {n}" in joined for n in range(8))


def test_a_huge_paragraph_is_split_at_sentences_then_spaces():
    sentence = "This sentence is about admissions and fees. "
    text = sentence * 60 + "x" * 900
    chunks = chunk_document(text, "text", max_chars=400, overlap=0)
    assert all(len(c.text) <= 400 for c in chunks)
    assert chunks[0].text.endswith("fees.")
    assert "".join(c.text for c in chunks).count("x") == 900


def test_chunking_is_deterministic_and_hashes_change_with_content():
    first = chunk_document(DOC, "markdown")
    assert first == chunk_document(DOC, "markdown")
    changed = chunk_document(DOC.replace("400", "450"), "markdown")
    assert [c.content_hash for c in first] != [c.content_hash for c in changed]
    assert first[0].content_hash == changed[0].content_hash


def test_text_and_pdf_formats():
    assert [c.heading for c in chunk_document("one\n\ntwo", "text")] == [""]
    pdf = chunk_document("page one text\fpage two text\f  ", "pdf")
    assert [c.heading for c in pdf] == ["Page 1", "Page 2"]
    assert chunk_document("   \n\n ", "markdown") == []


def test_chunk_size_settings_are_checked():
    with pytest.raises(ValueError):
        chunk_document("x", "text", max_chars=100, overlap=60)
    with pytest.raises(ValueError):
        chunk_document("x", "text", max_chars=10)


def test_file_formats_and_errors():
    assert detect_format("Guide.MD") == "markdown"
    assert read_knowledge_file("notes.txt", "Café hours\n".encode()).text == "Café hours\n"
    assert read_knowledge_file("bom.md", b"\xef\xbb\xbf# Hi").text == "# Hi"
    utf16 = "# Hello".encode("utf-16")
    assert read_knowledge_file("w.md", utf16).text == "# Hello"
    for name, data, message in [
        ("a.docx", b"x", ".md, .txt or .pdf"),
        ("a.md", b"", "empty"),
        ("a.md", b"   \n", "no text"),
        ("a.txt", b"\x00\x01\x02binary", "binary"),
        ("a.txt", b"caf\xe9 au lait", "UTF-8"),
        ("a.pdf", b"not a pdf", "not a PDF"),
        ("a.pdf", b"%PDF-1.4 garbage", "could not be read"),
    ]:
        with pytest.raises(KnowledgeFileError, match=message):
            read_knowledge_file(name, data)


def test_text_pdf_is_read_page_by_page_and_scanned_pdfs_are_refused():
    from tests.helpers.pdf import make_pdf

    data = make_pdf(
        [["Admissions open in April.", "Fees: 1200 per term."], ["Page two (contact)."]]
    )
    parsed = read_knowledge_file("brochure.pdf", data)
    assert parsed.fmt == "pdf" and parsed.pages == 2
    chunks = chunk_document(parsed.text, "pdf")
    assert [c.heading for c in chunks] == ["Page 1", "Page 2"]
    assert "Fees: 1200 per term." in chunks[0].text
    assert "(contact)" in chunks[1].text
    with pytest.raises(KnowledgeFileError, match="no text layer"):
        read_knowledge_file("scan.pdf", make_pdf([[], []]))
