"""Heading-aware chunking of knowledge documents (5B).

``chunk_document(text, fmt, max_chars, overlap)`` splits a document into ``Chunk``s of at most
``max_chars`` characters of body text:

* **markdown**: the text is cut into sections at ATX headings (``#`` to ``######``, outside fenced
  code blocks). Each chunk belongs to one section and carries its heading path
  ("Pricing > Discounts"), so a chunk never mixes two sections and is understandable on its own.
* **text**: one section without a heading.
* **pdf**: text extracted per page (see ``knowledge_files``) arrives as sections ``Page N``.

Inside a section, paragraphs (blank-line separated) are packed into chunks up to ``max_chars``. A
paragraph longer than that is split at sentence ends, then at spaces, and only as a last resort
mid-word. When a section needs more than one chunk, each chunk after the first starts with the last
``overlap`` characters of the previous one (cut at a word boundary), so a fact on a boundary is
found from either side. The same input always gives the same chunks, which keeps re-ingestion
idempotent.

The text that is embedded is ``Chunk.embed_text``: the document title, the heading path and the
body, so a chunk that only says "It costs 400 a month" is still found by a question about the
product.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Literal

DocFormat = Literal["markdown", "text", "pdf"]

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
PAGE_MARK = "\f"  # knowledge_files joins PDF pages with form feeds


@dataclass(frozen=True)
class Section:
    headings: tuple[str, ...]
    body: str


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    heading: str  # "A > B", or "" for text before any heading
    text: str
    content_hash: str

    def embed_text(self, title: str) -> str:
        parts = [title.strip(), self.heading, self.text]
        return "\n".join(p for p in parts if p)


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return re.sub(r"[ \t]+\n", "\n", text)


def split_sections(text: str, fmt: DocFormat) -> list[Section]:
    text = _clean(text)
    if fmt == "pdf":
        pages = text.split(PAGE_MARK)
        return [
            Section((f"Page {n}",), page.strip())
            for n, page in enumerate(pages, start=1)
            if page.strip()
        ]
    if fmt == "text":
        return [Section((), text.strip())] if text.strip() else []

    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    body: list[str] = []
    in_fence = False

    def flush() -> None:
        content = "\n".join(body).strip()
        if content:
            sections.append(Section(tuple(title for _, title in stack), content))
        body.clear()

    for line in text.split("\n"):
        if FENCE.match(line):
            in_fence = not in_fence
            body.append(line)
            continue
        match = None if in_fence else HEADING.match(line)
        if match is None:
            body.append(line)
            continue
        flush()
        level = len(match.group(1))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, match.group(2).strip()))
    flush()
    return sections


def _hard_split(text: str, limit: int) -> list[str]:
    pieces: list[str] = []
    while len(text) > limit:
        cut = text.rfind(" ", 0, limit + 1)
        if cut <= limit // 2:
            cut = limit
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return pieces


def _units(body: str, limit: int) -> list[str]:
    """Paragraphs of at most ``limit`` characters (long ones split by sentence, then by space)."""
    units: list[str] = []
    for paragraph in re.split(r"\n\s*\n", body):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= limit:
            units.append(paragraph)
            continue
        current = ""
        for sentence in SENTENCE_END.split(paragraph):
            for piece in _hard_split(sentence, limit):
                if current and len(current) + 1 + len(piece) > limit:
                    units.append(current)
                    current = piece
                else:
                    current = f"{current} {piece}".strip()
        if current:
            units.append(current)
    return units


def _tail(text: str, size: int) -> str:
    if size <= 0 or len(text) <= size:
        return "" if size <= 0 else text
    tail = text[-size:]
    space = tail.find(" ")
    return tail[space + 1 :] if 0 <= space < len(tail) - 1 else tail


def _pack(body: str, max_chars: int, overlap: int) -> list[str]:
    units = _units(body, max_chars - overlap if overlap else max_chars)
    chunks: list[str] = []
    current = ""
    for unit in units:
        joined = f"{current}\n\n{unit}" if current else unit
        if current and len(joined) > max_chars:
            chunks.append(current)
            carried = _tail(current, overlap)
            current = f"{carried}\n\n{unit}" if carried else unit
            if len(current) > max_chars:  # cannot happen with units <= max - overlap; be safe
                current = unit
        else:
            current = joined
    if current:
        chunks.append(current)
    return chunks


def chunk_document(
    text: str, fmt: DocFormat, *, max_chars: int = 1200, overlap: int = 150
) -> list[Chunk]:
    if max_chars < 50:
        raise ValueError("max_chars must be at least 50")
    if not 0 <= overlap < max_chars // 2:
        raise ValueError("overlap must be between 0 and half of max_chars")
    chunks: list[Chunk] = []
    for section in split_sections(text, fmt):
        heading = " > ".join(section.headings)
        for body in _pack(section.body, max_chars, overlap):
            digest = hashlib.sha256(f"{heading}\n{body}".encode()).hexdigest()[:16]
            chunks.append(Chunk(len(chunks), heading, body, digest))
    return chunks
