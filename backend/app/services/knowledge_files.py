"""Read an uploaded knowledge file into text (5B): Markdown, plain text, or a PDF with a text layer.

Scanned PDFs (images only) are refused with a clear message: there is no OCR. The extracted text is
what gets stored, chunked and indexed, so reindexing never needs the original file again.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import PurePath

from app.services.chunking import PAGE_MARK, DocFormat

logger = logging.getLogger(__name__)

EXTENSIONS: dict[str, DocFormat] = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
    ".pdf": "pdf",
}
CONTENT_TYPES = {"markdown": "text/markdown", "text": "text/plain", "pdf": "application/pdf"}
MIN_PDF_CHARS_PER_PAGE = 20
MAX_PDF_PAGES = 300


class KnowledgeFileError(ValueError):
    """The file cannot be used; the message is safe to show."""


@dataclass(frozen=True)
class ReadFile:
    fmt: DocFormat
    text: str
    pages: int | None = None


def detect_format(filename: str) -> DocFormat:
    suffix = PurePath(filename or "").suffix.lower()
    fmt = EXTENSIONS.get(suffix)
    if fmt is None:
        raise KnowledgeFileError("Upload a .md, .txt or .pdf file.")
    return fmt


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if encoding == "utf-16" and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            break
        return text
    raise KnowledgeFileError("The file is not UTF-8 text. Save it as UTF-8 and upload it again.")


def _read_pdf(data: bytes) -> ReadFile:
    if not data.startswith(b"%PDF-"):
        raise KnowledgeFileError("This is not a PDF file.")
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise KnowledgeFileError("The PDF is password-protected. Upload an unlocked copy.")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise KnowledgeFileError(
                f"The PDF has more than {MAX_PDF_PAGES} pages. Split it first."
            )
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except KnowledgeFileError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError) as exc:
        logger.info("unreadable pdf: %s", exc)
        raise KnowledgeFileError("The PDF could not be read. It may be damaged.") from exc
    text_chars = sum(len(p) for p in pages)
    if not pages or text_chars < MIN_PDF_CHARS_PER_PAGE * len(pages) / 2:
        raise KnowledgeFileError(
            "The PDF has no text layer (it looks scanned). Upload a text PDF or a .md/.txt file."
        )
    return ReadFile("pdf", PAGE_MARK.join(pages), pages=len(pages))


def read_knowledge_file(filename: str, data: bytes) -> ReadFile:
    fmt = detect_format(filename)
    if not data:
        raise KnowledgeFileError("The file is empty.")
    if fmt == "pdf":
        return _read_pdf(data)
    if b"\x00" in data[:4096] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise KnowledgeFileError("The file looks binary, not text.")
    text = _decode(data).replace("\x00", "")
    if not text.strip():
        raise KnowledgeFileError("The file has no text.")
    return ReadFile(fmt, text)
