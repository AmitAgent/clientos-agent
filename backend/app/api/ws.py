"""Realtime API (12D).

* ``POST /realtime/ticket``: signed in as usual, returns a short-lived ticket for the current
  workspace and the WebSocket URL.
* ``WS /ws?ticket=...``: subscribes to the user's channel and the ticket's workspace channel and
  forwards every event as JSON text. The first message is ``{"type": "ready"}`` once subscribed;
  ``ping`` from the client gets ``pong``. A missing or bad ticket closes with code 4401.

The socket never touches the database: the ticket proves who the user is and that they belonged
to the workspace when it was issued, and it expires within a minute.
"""

import asyncio
import contextlib
import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.services import realtime

logger = logging.getLogger(__name__)

router = APIRouter(tags=["realtime"])
UNAUTHORIZED = 4401


class TicketRead(BaseModel):
    ticket: str
    url: str
    expires_in: int


@router.post("/realtime/ticket", response_model=TicketRead, dependencies=Authorized)
async def ticket(user: CurrentUser, workspace: CurrentWorkspace) -> TicketRead:
    settings = get_settings()
    return TicketRead(
        ticket=realtime.make_ticket(user.id, workspace.id, settings),
        url=realtime.socket_url(settings),
        expires_in=settings.realtime_ticket_seconds,
    )


@router.websocket("/ws")
async def socket(websocket: WebSocket) -> None:
    try:
        found = realtime.read_ticket(websocket.query_params.get("ticket", ""), get_settings())
    except AppError:
        await websocket.close(code=UNAUTHORIZED)
        return
    await websocket.accept()
    channels = [
        realtime.user_channel(found.user_id),
        realtime.workspace_channel(found.workspace_id),
    ]
    broker = realtime.get_broker()
    try:
        async with broker.subscribe(channels) as messages:
            await websocket.send_text(json.dumps({"type": "ready"}))

            async def forward() -> None:
                async for message in messages:
                    await websocket.send_text(message)

            async def listen() -> None:
                while True:
                    text = await websocket.receive_text()
                    if text == "ping":
                        await websocket.send_text(json.dumps({"type": "pong"}))

            tasks = [asyncio.create_task(forward()), asyncio.create_task(listen())]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                    with contextlib.suppress(BaseException):
                        await task
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # Redis down: close; the page falls back to polling
        logger.warning("realtime socket closed", extra={"error": str(exc)[:200]})
        with contextlib.suppress(Exception):
            await websocket.close(code=1011)
