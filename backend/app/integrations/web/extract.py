"""Clean text, title and links from a fetched page (4A), using trafilatura and lxml."""

from __future__ import annotations

import copy
import re
import warnings
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urldefrag, urljoin, urlsplit

import lxml.html
from lxml import etree

with warnings.catch_warnings():
    # trafilatura imports urllib3's optional SOCKS support, which warns when PySocks is absent.
    warnings.simplefilter("ignore")
    import trafilatura

MAX_LINKS = 300
MAX_LINK_TEXT = 200
MIN_MAIN_TEXT = 200
_SPACES = re.compile(r"[ \t\r\f\v]+")
_BLANK_LINES = re.compile(r"\n{3,}")


@dataclass
class Extracted:
    title: str | None
    text: str
    links: list[dict[str, Any]] = field(default_factory=list)


def _clean(text: str) -> str:
    lines = [_SPACES.sub(" ", line).strip() for line in text.splitlines()]
    return _BLANK_LINES.sub("\n\n", "\n".join(lines)).strip()


def _site(host: str) -> str:
    return host.lower().removeprefix("www.")


def _links(tree: Any, base_url: str) -> list[dict[str, Any]]:
    base_host = _site(urlsplit(base_url).hostname or "")
    seen: set[str] = set()
    links = []
    for anchor in tree.iter("a"):
        href = (anchor.get("href") or "").strip()
        if not href:
            continue
        absolute, _ = urldefrag(urljoin(base_url, href))
        parts = urlsplit(absolute)
        if parts.scheme not in ("http", "https") or not parts.hostname or absolute in seen:
            continue
        seen.add(absolute)
        text = _SPACES.sub(" ", anchor.text_content()).strip()[:MAX_LINK_TEXT]
        links.append(
            {"url": absolute, "text": text, "internal": _site(parts.hostname) == base_host}
        )
        if len(links) >= MAX_LINKS:
            break
    return links


def _fallback_text(tree: Any) -> str:
    body = copy.deepcopy(tree)
    for element in body.xpath("//script|//style|//noscript|//template|//svg|//head"):
        element.drop_tree()
    for element in body.iter("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"):
        element.tail = "\n" + (element.tail or "")
    return _clean(body.text_content())


def extract_html(raw: bytes, base_url: str, charset: str | None) -> Extracted:
    parser = lxml.html.HTMLParser(encoding=charset, remove_comments=True)
    try:
        tree = lxml.html.document_fromstring(raw, parser=parser)
    except (etree.ParserError, LookupError, ValueError):
        return Extracted(title=None, text="")
    title_element = tree.find(".//title")
    title = (
        _SPACES.sub(" ", title_element.text_content()).strip()
        if title_element is not None
        else None
    )
    links = _links(tree, base_url)
    text = trafilatura.extract(
        copy.deepcopy(tree),
        url=base_url,
        output_format="txt",
        include_comments=False,
        include_tables=True,
        favor_recall=True,
        deduplicate=False,
    )
    # trafilatura drops boilerplate but can return nothing for very short pages, which small
    # business sites often are; only then fall back to the whole body text.
    cleaned = _clean(text or "")
    if len(cleaned) < MIN_MAIN_TEXT:
        fallback = _fallback_text(tree)
        if len(fallback) > len(cleaned):
            cleaned = fallback
    return Extracted(title=title or None, text=cleaned, links=links)


def extract_plain(raw: bytes, charset: str | None) -> Extracted:
    return Extracted(title=None, text=_clean(raw.decode(charset or "utf-8", errors="replace")))
