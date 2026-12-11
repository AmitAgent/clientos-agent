"""Proposal export (6L): a proposal as a standalone HTML page or a PDF.

``render_html`` fills ``templates/proposal.html`` (Jinja, autoescaped) with the proposal's sections
and the company's branding; the bundled Noto Sans and Noto Sans Devanagari fonts are embedded as
data URLs, so Hindi renders the same on any machine and the page needs no network. ``render_pdf``
prints that HTML with headless Chromium (``--print-to-pdf``), found through ``PDF_CHROMIUM_PATH`` or
the usual install locations (see ``find_chromium``).

Branding comes from the approved ``company_profile`` knowledge document: a ``Company name: ...``
line (or its first heading other than "Company profile") and its "Contact" section. The owner-only
price band is never part of an export: only the proposal's own text is rendered.
"""

from __future__ import annotations

import asyncio
import base64
import glob
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.builder import SolutionProposal
from app.models.knowledge_document import DocStatus, KnowledgeDocument
from app.models.organization import Organization
from app.services.tenancy import scoped_select

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
FONTS = TEMPLATES / "fonts"
PDF_TIMEOUT_SECONDS = 60
CHROMIUM_NAMES = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "chrome-headless-shell",
    "chrome",
)
CHROMIUM_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-*/"
    "chrome-headless-shell",
    "~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-*/"
    "chrome-headless-shell",
    "~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome",
)
TEXT = {
    "en": {"prepared_for": "Prepared for", "version": "Version", "one_page": "One-page summary"},
    "hi": {"prepared_for": "के लिए तैयार", "version": "संस्करण", "one_page": "एक पृष्ठ का सारांश"},
}


class ExportError(Exception):
    """The export cannot be produced; the message is safe to show."""


@dataclass
class Branding:
    company: str | None = None
    contact: list[str] = field(default_factory=list)


# --- Branding ------------------------------------------------------------------------------------

COMPANY_LINE = re.compile(r"^\s*(?:\*\*)?company name(?:\*\*)?\s*:\s*(.+?)\s*$", re.I | re.M)


def branding_from_text(text: str) -> Branding:
    branding = Branding()
    match = COMPANY_LINE.search(text or "")
    if match:
        branding.company = match.group(1).strip()
    else:
        for line in (text or "").splitlines():
            heading = line.lstrip("#").strip()
            if line.startswith("#") and heading and heading.lower() != "company profile":
                if not line.startswith("##"):
                    branding.company = heading
                break
    contact = re.search(r"^##\s*contact\s*$(.*?)(?=^##\s|\Z)", text or "", re.I | re.M | re.S)
    if contact:
        branding.contact = [
            line.strip(" -*")
            for line in contact.group(1).splitlines()
            if line.strip() and not line.strip().upper().startswith("TODO")
        ][:4]
    return branding


async def company_branding(session: AsyncSession, workspace_id: Any) -> Branding:
    document = await session.scalar(
        scoped_select(KnowledgeDocument, workspace_id)
        .where(
            KnowledgeDocument.doc_type == "company_profile",
            KnowledgeDocument.approved.is_(True),
            KnowledgeDocument.status == DocStatus.INDEXED.value,
        )
        .order_by(KnowledgeDocument.updated_at.desc())
        .limit(1)
    )
    return branding_from_text(document.text) if document is not None else Branding()


# --- HTML ----------------------------------------------------------------------------------------


@lru_cache(maxsize=1)
def environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES),
        autoescape=select_autoescape(["html"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["paragraphs"] = paragraphs
    return env


@lru_cache(maxsize=1)
def font_faces() -> dict[str, str]:
    """The bundled fonts as base64 data, so the page renders offline and identically."""
    return {
        name: base64.b64encode((FONTS / f"{name}.ttf").read_bytes()).decode("ascii")
        for name in ("NotoSans", "NotoSansDevanagari")
    }


BULLET = re.compile(r"^\s*[-*•]\s+")
NUMBERED = re.compile(r"^\s*\d+[.)]\s+")


def paragraphs(text: str) -> list[dict[str, Any]]:
    """Group a section body into paragraphs, bullet lists (``- ``) and numbered lists (``1. ``)
    for the template. Consecutive prose lines join into one paragraph until a blank line."""
    blocks: list[dict[str, Any]] = []
    for line in (text or "").splitlines():
        if not line.strip():
            blocks.append({"break": True})
            continue
        kind, pattern = (
            ("list", BULLET)
            if BULLET.match(line)
            else ("steps", NUMBERED)
            if NUMBERED.match(line)
            else ("text", None)
        )
        value = pattern.sub("", line).strip() if pattern else line.strip()
        last = blocks[-1] if blocks else None
        if last is not None and kind in last:
            if kind == "text":
                last["text"] += " " + value
            else:
                last[kind].append(value)
        else:
            blocks.append({kind: value if kind == "text" else [value]})
    return [b for b in blocks if "break" not in b]


def render_html(
    proposal: SolutionProposal,
    organization: Organization,
    branding: Branding,
    *,
    generated_at: datetime | None = None,
) -> str:
    language = proposal.language if proposal.language in TEXT else "en"
    return (
        environment()
        .get_template("proposal.html")
        .render(
            proposal=proposal,
            organization=organization,
            branding=branding,
            sections=list(proposal.sections or []),
            one_page=list(proposal.one_page or []),
            language=language,
            t=TEXT[language],
            fonts=font_faces(),
            generated_at=(generated_at or proposal.created_at),
        )
    )


async def proposal_html(session: AsyncSession, proposal: SolutionProposal) -> str:
    organization = await session.get(Organization, proposal.organization_id)
    if organization is None:
        raise ExportError("The organization no longer exists.")
    branding = await company_branding(session, proposal.workspace_id)
    return render_html(proposal, organization, branding)


# --- PDF -----------------------------------------------------------------------------------------


def find_chromium(configured: str | None = None) -> str | None:
    """``PDF_CHROMIUM_PATH`` when set, else a Chromium or Chrome on PATH or in a usual place."""
    if configured:
        return configured if os.access(configured, os.X_OK) else None
    for name in CHROMIUM_NAMES:
        found = shutil.which(name)
        if found:
            return found
    for pattern in CHROMIUM_PATHS:
        for path in sorted(glob.glob(os.path.expanduser(pattern)), reverse=True):
            if os.access(path, os.X_OK):
                return path
    return None


async def render_pdf(html: str, chromium: str | None) -> bytes:
    if chromium is None:
        raise ExportError(
            "PDF export needs Chromium or Chrome. Install one, or set PDF_CHROMIUM_PATH in "
            "backend/.env (see docs/ESTIMATION.md, 'Proposal export')."
        )
    with tempfile.TemporaryDirectory(prefix="proposal-") as folder:
        source = Path(folder) / "proposal.html"
        target = Path(folder) / "proposal.pdf"
        source.write_text(html, encoding="utf-8")
        process = await asyncio.create_subprocess_exec(
            chromium,
            "--headless",
            "--disable-gpu",
            "--no-sandbox",
            "--no-first-run",
            "--disable-extensions",
            "--no-pdf-header-footer",
            f"--user-data-dir={Path(folder) / 'profile'}",
            f"--print-to-pdf={target}",
            source.as_uri(),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), PDF_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            process.kill()
            raise ExportError("PDF rendering timed out.") from exc
        if not target.exists() or target.stat().st_size == 0:
            detail = (stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:]
            raise ExportError("PDF rendering failed" + (f": {detail[0]}" if detail else "."))
        return target.read_bytes()


def filename(proposal: SolutionProposal, organization_name: str, extension: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", organization_name.lower()).strip("-") or "proposal"
    return f"proposal-{slug[:60]}-v{proposal.version}.{extension}"
