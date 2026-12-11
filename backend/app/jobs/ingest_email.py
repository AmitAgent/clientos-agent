"""Inbound email ingestion (9G).

Payloads:

* ``{"source": "mailpit"}``: read unread messages from Mailpit's API (development), ingest the
  ones that are not our own outbound mail, and mark them read. Also run by ``make mail-ingest``.
* ``{"source": "<name>", "raw_b64": "..."}``: ingest one raw message.

Matching ignores the job's workspace: a message finds its organization (or its channel's
workspace) by itself (``services/inbound_email.py``).
"""

from __future__ import annotations

import base64
import logging
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.models.communication import CommunicationChannel
from app.services import inbound_email

logger = logging.getLogger(__name__)

INGEST_EMAIL_JOB = "ingest_email"


async def _our_addresses(session: AsyncSession) -> set[str]:
    rows = await session.scalars(
        select(func.lower(CommunicationChannel.sender_address)).where(
            CommunicationChannel.kind == "email", CommunicationChannel.sender_address.is_not(None)
        )
    )
    return {inbound_email.base_address(r) for r in rows if r}


async def poll_mailpit(
    session: AsyncSession, settings: Settings, client: httpx.AsyncClient | None = None
) -> dict[str, int]:
    """Ingest Mailpit's unread messages. Commits after each one; publishes message.received."""
    counts = {"read": 0, "skipped_outbound": 0}
    base = settings.mailpit_api_url.rstrip("/")
    own = client is None
    http = client or httpx.AsyncClient(timeout=10)
    try:
        listing = (await http.get(f"{base}/api/v1/messages", params={"limit": 200})).json()
        ours = await _our_addresses(session)
        done: list[str] = []
        for item in listing.get("messages") or []:
            if item.get("Read"):
                continue
            mid = item["ID"]
            sender = str((item.get("From") or {}).get("Address", "")).lower()
            done.append(mid)
            if inbound_email.base_address(sender) in ours:  # our own outbound mail
                counts["skipped_outbound"] += 1
                continue
            raw = (await http.get(f"{base}/api/v1/message/{mid}/raw")).content
            result = await inbound_email.ingest(session, raw, "mailpit")
            await session.commit()
            await inbound_email.publish(result)
            counts[result.result] = counts.get(result.result, 0) + 1
            counts["read"] += 1
        if done:
            await http.put(f"{base}/api/v1/messages", json={"IDs": done, "Read": True})
    except httpx.HTTPError as exc:
        raise PermanentJobError(f"Mailpit is not reachable at {base}: {exc}") from exc
    finally:
        if own:
            await http.aclose()
    return counts


@job(INGEST_EMAIL_JOB)
async def ingest_email(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    source = str(payload.get("source") or "")
    if source == "mailpit" and "raw_b64" not in payload:
        return await poll_mailpit(ctx.session, get_settings())
    try:
        raw = base64.b64decode(payload["raw_b64"], validate=True)
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("The job has no valid raw_b64 message.") from exc
    result = await inbound_email.ingest(ctx.session, raw, source or "raw")
    await ctx.session.commit()
    await inbound_email.publish(result)
    return {"result": result.result}
