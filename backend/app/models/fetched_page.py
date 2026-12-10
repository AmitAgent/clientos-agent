"""Cache of fetched public web pages (4A).

Deliberately not workspace-scoped: it holds only public page content, keyed by URL, so every
workspace shares one copy and a page is not fetched twice. Which workspace used a page is recorded
by the research run that asked for it (4D), never here.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model


class FetchedPage(Model):
    __tablename__ = "fetched_pages"

    # Normalized request URL (lowercase scheme and host, no fragment, no default port).
    url: Mapped[str] = mapped_column(String(2048), unique=True)
    final_url: Mapped[str] = mapped_column(String(2048))
    status_code: Mapped[int] = mapped_column(Integer)
    content_type: Mapped[str] = mapped_column(String(100))
    title: Mapped[str | None] = mapped_column(Text, default=None)
    text: Mapped[str] = mapped_column(Text)
    # [{"url": ..., "text": ..., "internal": bool}], at most MAX_LINKS.
    links: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    content_hash: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
