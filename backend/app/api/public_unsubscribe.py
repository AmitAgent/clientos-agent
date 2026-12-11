"""Public unsubscribe page (9D). No login: the signed token is the only credential.

* ``GET /u/{token}``: a confirmation page with one button. Opening the link does not unsubscribe
  by itself, because mail scanners open links in every message they check.
* ``POST /u/{token}``: unsubscribes (the page's button, and the RFC 8058 one-click POST that
  mail apps send from the ``List-Unsubscribe-Post`` header). Idempotent.

A changed or malformed token gets a 400 page.
"""

import html
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.services import unsubscribe

router = APIRouter(prefix="/u", tags=["unsubscribe"], include_in_schema=False)
Session = Annotated[AsyncSession, Depends(get_session)]

STYLE = (
    "font-family:Arial,sans-serif;max-width:480px;margin:64px auto;padding:0 16px;"
    "color:#222;line-height:1.5"
)


def page(title: str, body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<meta name="robots" content="noindex"><title>{html.escape(title)}</title></head>'
        f'<body style="{STYLE}"><h1 style="font-size:20px">{html.escape(title)}</h1>{body}'
        "</body></html>",
        status_code=status_code,
    )


def invalid() -> HTMLResponse:
    return page(
        "Link not valid",
        "<p>This unsubscribe link is not valid. Reply to the email with the word "
        "<em>unsubscribe</em> and we will stop writing to you.</p>",
        400,
    )


@router.get("/{token}", response_class=HTMLResponse)
async def confirm(token: str) -> HTMLResponse:
    try:
        data = unsubscribe.read_token(token, get_settings())
    except AppError:
        return invalid()
    address = html.escape(data.address)
    return page(
        "Unsubscribe",
        f"<p>Stop all emails to <strong>{address}</strong>?</p>"
        f'<form method="post" action="/u/{html.escape(token)}">'
        '<button type="submit" style="padding:8px 16px;font-size:16px">Unsubscribe</button>'
        "</form>",
    )


@router.post("/{token}", response_class=HTMLResponse)
async def apply(token: str, session: Session) -> HTMLResponse:
    try:
        data = unsubscribe.read_token(token, get_settings())
    except AppError:
        return invalid()
    await unsubscribe.unsubscribe(session, data)
    await session.commit()
    return page(
        "You are unsubscribed",
        f"<p>We will not email <strong>{html.escape(data.address)}</strong> again.</p>",
    )
