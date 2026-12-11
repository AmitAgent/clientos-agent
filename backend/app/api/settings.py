"""Settings status endpoints (9F)."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.db.session import get_session
from app.models.communication import ChannelStatus, CommunicationChannel
from app.services import dns_check
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/settings", tags=["settings"])
Session = Annotated[AsyncSession, Depends(get_session)]


async def sending_domains(session: AsyncSession, workspace_id: uuid.UUID) -> list[str]:
    rows = await session.scalars(
        scoped_select(CommunicationChannel, workspace_id)
        .where(
            CommunicationChannel.kind == "email",
            CommunicationChannel.status == ChannelStatus.ACTIVE.value,
            CommunicationChannel.sender_address.is_not(None),
        )
        .order_by(CommunicationChannel.created_at)
    )
    domains: list[str] = []
    for row in rows:
        domain = str(row.sender_address).rsplit("@", 1)[-1].lower()
        if domain not in domains:
            domains.append(domain)
    return domains


@router.get("/email-auth")
async def email_auth(
    workspace: CurrentWorkspace,
    session: Session,
    domain: Annotated[str | None, Query(max_length=253)] = None,
    mail_from: Annotated[str | None, Query(max_length=253)] = None,
) -> dict[str, Any]:
    """SPF, DKIM and DMARC status of the sending domain (the active email channel's, by
    default), and of the custom MAIL FROM domain when given."""
    if not domain:
        domains = await sending_domains(session, workspace.id)
        if not domains:
            raise AppError(
                "no_sending_domain", "Add an active email channel or pass ?domain=.", 404
            )
        domain = domains[0]
    report = await dns_check.check_domain(domain, get_settings(), mail_from=mail_from)
    return report.as_dict()
