"""Settings (9F, 14B): email authentication, integration status and tests, the test email, and
the workspace's send policy. Nothing here returns a secret's value."""

import time
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.integrations.email.base import EmailSendError
from app.models.communication import ChannelStatus, CommunicationChannel
from app.services import dns_check, workspace_settings
from app.services.dispatch import send_owner_email
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/settings", tags=["settings"], dependencies=Authorized)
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


# --- Integrations (14B) --------------------------------------------------------------------------


@router.get("/integrations")
async def list_integrations(
    request: Request, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    """Each integration: configured or not, the provider, non-secret details, the last test."""
    items = await workspace_settings.integrations(session, workspace.id, request.app.state.settings)
    await session.commit()
    return {"items": items}


@router.post("/integrations/{key}/test")
async def test_integration(
    key: str, request: Request, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    result = await workspace_settings.run_test(
        session, workspace.id, key, request.app.state.settings
    )
    await session.commit()
    return result


class TestEmail(BaseModel):
    to: str | None = None


@router.post("/test-email")
async def send_test_email(
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
    body: TestEmail | None = None,
) -> dict[str, Any]:
    """Email the owner (or ``to``, which must be the owner's address) through the notification
    provider: in development it arrives in Mailpit."""
    settings = request.app.state.settings
    to = (body.to if body and body.to else None) or user.email
    if to.lower() != user.email.lower():
        raise AppError("owner_only", "The test email goes to your own address only.", 422)
    started = time.monotonic()
    # A unique subject, so the owner (and a test) can tell this email from earlier ones.
    subject = f"ClientOS AI test email {uuid.uuid4().hex[:8]}"
    try:
        provider_id = await send_owner_email(
            to=to,
            subject=subject,
            text="This is a test email from ClientOS AI Settings. Email delivery works.",
            html="<p>This is a test email from ClientOS AI Settings. Email delivery works.</p>",
            settings=settings,
        )
        ok, message = (
            True,
            f"Sent to {to} through {settings.notify_email_provider} ({provider_id}).",
        )
    except (EmailSendError, AppError) as exc:
        ok, message = False, f"Could not send: {exc}"
    result = await workspace_settings.record_test(
        session, workspace.id, "email", ok, message, started
    )
    await session.commit()
    return {**result, "subject": subject}


# --- Send policy (14B) ---------------------------------------------------------------------------


@router.get("/policy")
async def get_policy(
    request: Request, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    found = await workspace_settings.overrides(session, workspace.id)
    return workspace_settings.policy_view(request.app.state.settings, found)


@router.put("/policy")
async def put_policy(
    changes: dict[str, Any], request: Request, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    """Change policy values; ``null`` returns a value to the environment's default. The send
    policy applies them to the next draft it evaluates."""
    policy = await workspace_settings.update_policy(session, workspace.id, changes)
    await audit_action(request, session, "policy.update", target_type="workspace", details=changes)
    await session.commit()
    return workspace_settings.policy_view(request.app.state.settings, policy)
