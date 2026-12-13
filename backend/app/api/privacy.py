"""Personal data export and erasure for one contact (15C). Owners and admins only
(``privacy.manage``); both are recorded in the audit log."""

import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.api.organizations import _get_contact, _get_organization
from app.core.permissions import Authorized
from app.db.session import get_session
from app.services import privacy

router = APIRouter(
    prefix="/organizations/{org_id}/contacts/{contact_id}",
    tags=["privacy"],
    dependencies=Authorized,
)
Session = Annotated[AsyncSession, Depends(get_session)]


class ErasureRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.get("/export")
async def export_contact(
    org_id: uuid.UUID,
    contact_id: uuid.UUID,
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
) -> Response:
    """Everything held about this contact, as a JSON download."""
    org = await _get_organization(session, org_id, workspace.id)
    contact = await _get_contact(session, org, contact_id)
    data = await privacy.export_contact(session, workspace.id, contact)
    await audit_action(
        request,
        session,
        "contact.export",
        target_type="contact",
        target_id=contact.id,
        details={"messages": len(data["messages"]), "drafts": len(data["drafts"])},
    )
    await session.commit()
    return Response(
        json.dumps(data, indent=2, ensure_ascii=False),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="contact-{contact.id}.json"'},
    )


@router.post("/erase")
async def erase_contact(
    org_id: uuid.UUID,
    contact_id: uuid.UUID,
    body: ErasureRequest,
    request: Request,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> dict[str, Any]:
    """Erase the contact's personal data. Their email and phone stay suppressed."""
    org = await _get_organization(session, org_id, workspace.id)
    contact = await _get_contact(session, org, contact_id)
    result = await privacy.erase_contact(
        session, workspace.id, contact, reason=body.reason, user=user
    )
    if not result.already_erased:
        await audit_action(
            request,
            session,
            "contact.erase",
            target_type="contact",
            target_id=contact.id,
            details={**result.as_dict(), "reason": body.reason},
        )
    await session.commit()
    return result.as_dict()
