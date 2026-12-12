"""Sync a WhatsApp channel's message templates from the provider (10B). Payload:
``{"channel_id": ...}`` (optional: the workspace's first WhatsApp channel)."""

import uuid
from typing import Any

from app.core.config import get_settings
from app.core.errors import AppError
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.services import whatsapp_templates

SYNC_TEMPLATES_JOB = "sync_whatsapp_templates"


@job(SYNC_TEMPLATES_JOB)
async def sync_whatsapp_templates(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        channel_id = uuid.UUID(payload["channel_id"]) if payload.get("channel_id") else None
        channel = await whatsapp_templates.whatsapp_channel(
            ctx.session, ctx.job.workspace_id, channel_id
        )
        counts = await whatsapp_templates.sync(ctx.session, channel, get_settings())
    except (ValueError, AppError) as exc:
        if isinstance(exc, AppError) and exc.status_code >= 500:
            raise  # the provider was unreachable: retry
        raise PermanentJobError(str(exc)) from exc
    await ctx.session.commit()
    return counts
