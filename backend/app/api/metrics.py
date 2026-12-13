"""``GET /metrics`` (15E): Prometheus text format, for a scraper or a quick curl.

Protected by ``METRICS_TOKEN`` (``Authorization: Bearer <token>``). In production the endpoint
is off (404) until a token is set; elsewhere it is open when no token is set.
"""

import hmac
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.db.session import get_session
from app.services import system_health

router = APIRouter(tags=["system"])


@router.get("/metrics", response_class=PlainTextResponse)
async def metrics(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)]
) -> PlainTextResponse:
    settings = request.app.state.settings
    token = settings.metrics_token.get_secret_value()
    if not token:
        if settings.app_env == "production":
            raise AppError("not_found", "Not found.", 404)
    else:
        given = request.headers.get("authorization", "")
        if not hmac.compare_digest(given.encode(), f"Bearer {token}".encode()):
            raise AppError("not_authenticated", "Metrics need the metrics token.", 401)
    snap = await system_health.collect(session, settings)
    return PlainTextResponse(system_health.prometheus(snap), media_type="text/plain; version=0.0.4")
