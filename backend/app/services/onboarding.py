"""Client onboarding to an existing product: start it, record what is agreed, tick the steps."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.client import Client, ClientContact, RelationshipKind
from app.models.client_onboarding import ClientOnboarding
from app.models.organization_contact import OrganizationContact
from app.schemas.clients import OnboardingRead, OnboardingStep
from app.services import clients
from app.services.products import get_product
from app.services.projects import require_live
from app.services.tenancy import get_scoped, scoped_select


async def find(
    session: AsyncSession, client: Client, *, lock: bool = False
) -> ClientOnboarding | None:
    statement = scoped_select(ClientOnboarding, client.workspace_id).where(
        ClientOnboarding.client_id == client.id
    )
    row: ClientOnboarding | None = await session.scalar(
        statement.with_for_update() if lock else statement
    )
    return row


async def for_change(session: AsyncSession, client: Client) -> ClientOnboarding:
    """The client's onboarding, locked so two people ticking steps cannot undo each other."""
    require_live(client)
    row = await find(session, client, lock=True)
    if row is None:
        raise AppError("onboarding_not_started", "Onboarding has not been started.", 404)
    return row


async def start(
    session: AsyncSession, client: Client, product_key: str, *, user_id: uuid.UUID | None
) -> ClientOnboarding:
    require_live(client)
    product = get_product(product_key)
    if await find(session, client) is not None:
        raise AppError("onboarding_started", "Onboarding was already started.", 409)
    row = ClientOnboarding(
        workspace_id=client.workspace_id,
        client_id=client.id,
        product_key=product.key,
        created_by_id=user_id,
    )
    session.add(row)
    clients.record(
        session,
        client,
        RelationshipKind.MILESTONE.value,
        f"{product.name} onboarding started.",
        user_id=user_id,
    )
    await session.flush()
    return row


async def _check_owner(session: AsyncSession, client: Client, contact_id: uuid.UUID) -> None:
    contact = await get_scoped(session, OrganizationContact, contact_id, client.workspace_id)
    linked = await session.scalar(
        scoped_select(ClientContact, client.workspace_id).where(
            ClientContact.client_id == client.id, ClientContact.contact_id == contact_id
        )
    )
    if contact is None or contact.erased_at is not None or linked is None:
        raise AppError("contact_not_found", "Choose one of this client's contacts.", 422)


async def update(
    session: AsyncSession,
    client: Client,
    row: ClientOnboarding,
    changes: dict[str, Any],
    *,
    user_id: uuid.UUID | None,
) -> None:
    """Apply owner, package and step changes. ``steps`` maps a step to done or not done."""
    product = get_product(row.product_key)
    steps: dict[str, bool] = changes.pop("steps", None) or {}
    known = {key for key, _ in product.onboarding_steps}
    if unknown := sorted(set(steps) - known):
        raise AppError("unknown_step", f"Unknown onboarding step: {', '.join(unknown)}.", 422)
    if changes.get("owner_contact_id") is not None:
        await _check_owner(session, client, changes["owner_contact_id"])
    for field, value in changes.items():
        setattr(row, field, value)

    done = dict(row.checklist)
    for key, value in steps.items():
        if not value:
            done.pop(key, None)
        elif key not in done:
            done[key] = {
                "at": clients.now().isoformat(),
                "by": str(user_id) if user_id else None,
            }
    row.checklist = done
    if known <= set(done):
        if row.completed_at is None:
            row.completed_at = clients.now()
            clients.record(
                session,
                client,
                RelationshipKind.MILESTONE.value,
                f"{product.name} onboarding completed.",
                user_id=user_id,
            )
    else:
        row.completed_at = None
    await session.flush()


def read(row: ClientOnboarding, *, show_fees: bool) -> OnboardingRead:
    product = get_product(row.product_key)
    return OnboardingRead(
        product=product.name,
        owner_contact_id=row.owner_contact_id,
        package=row.package,
        fees_visible=show_fees,
        setup_fee=row.setup_fee if show_fees else None,
        recurring_fee=row.recurring_fee if show_fees else None,
        fee_period=row.fee_period if show_fees else None,
        currency=row.currency,
        steps=[
            OnboardingStep(
                key=key,
                label=label,
                done=key in row.checklist,
                done_at=row.checklist.get(key, {}).get("at"),
            )
            for key, label in product.onboarding_steps
        ],
        completed_at=row.completed_at,
    )
