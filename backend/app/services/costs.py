"""Cost tracking (19B): the ledger and the cost per qualified prospect and per client.

``sync`` brings the ledger up to date from what is already tracked, idempotently (one row per
source record, updated in place):

=========== ============================================ ======== ==============================
category    source                                       currency amount
=========== ============================================ ======== ==============================
inference   agent_executions                             USD      ``cost_usd`` of the execution
discovery   discovery_runs                               USD      ``estimated_cost_usd``
email       sent outbound email (communication_logs)     USD      ``EMAIL_COST_USD``
whatsapp    sent outbound WhatsApp (not by hand)         INR      ``WHATSAPP_COST_INR``
sms         sent outbound SMS                            INR      the ``cost_inr`` stored at send
voice       ended calls with a duration                  INR      minutes × voice rate per minute
manual      added by the owner                           any      as entered
=========== ============================================ ======== ==============================

Messages sent by hand (provider ``manual``) and simulated ones cost nothing and are skipped.
Currencies are never converted; every figure is per currency.

A *qualified prospect* is an organization whose lead reached Interested or later (Interested,
Human intervention, Demo scheduled, Converted) at any time; a *client* is a live client row.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.agent_execution import AgentExecution
from app.models.call import Call
from app.models.client import Client
from app.models.communication import CommunicationLog, Direction
from app.models.cost_entry import CostCategory, CostEntry
from app.models.discovery_run import DiscoveryRun
from app.models.lead import Lead, LeadActivity
from app.services.merge import MoveRowsMergeHandler, register_merge_handler
from app.services.tenancy import scoped_select

QUALIFIED_STAGES = ("interested", "human_intervention", "demo_scheduled", "converted")
SENT_STATUSES = ("sent", "delivered", "read", "bounced", "complained")
FREE_PROVIDERS = ("manual", "simulated", "pasted")


def _day(value: datetime | None, fallback: datetime) -> date:
    return (value or fallback).date()


async def _existing(
    session: AsyncSession, workspace_id: uuid.UUID
) -> dict[tuple[str, uuid.UUID], CostEntry]:
    rows = await session.scalars(
        scoped_select(CostEntry, workspace_id).where(CostEntry.source_id.is_not(None))
    )
    return {(r.source_type, r.source_id): r for r in rows if r.source_id is not None}


def _put(
    session: AsyncSession,
    existing: dict[tuple[str, uuid.UUID], CostEntry],
    workspace_id: uuid.UUID,
    *,
    source_type: str,
    source_id: uuid.UUID,
    category: str,
    amount: Decimal,
    currency: str,
    on: date,
    organization_id: uuid.UUID | None = None,
    campaign_id: uuid.UUID | None = None,
) -> bool:
    row = existing.get((source_type, source_id))
    if row is None:
        row = CostEntry(
            workspace_id=workspace_id,
            source_type=source_type,
            source_id=source_id,
            category=category,
            amount=amount,
            currency=currency,
            occurred_on=on,
            organization_id=organization_id,
            campaign_id=campaign_id,
        )
        session.add(row)
        existing[(source_type, source_id)] = row
        return True
    row.amount, row.currency, row.occurred_on = amount, currency, on
    row.organization_id, row.campaign_id = organization_id, campaign_id
    return False


async def sync(session: AsyncSession, workspace_id: uuid.UUID, settings: Settings) -> int:
    """Bring the ledger up to date (see the module notes). Returns the rows added. Flushes."""
    existing = await _existing(session, workspace_id)
    added = 0
    for execution in await session.scalars(scoped_select(AgentExecution, workspace_id)):
        if not execution.cost_usd:
            continue
        org_id = execution.entity_id if execution.entity_type == "organization" else None
        added += _put(
            session,
            existing,
            workspace_id,
            source_type="agent_execution",
            source_id=execution.id,
            category=CostCategory.INFERENCE.value,
            amount=Decimal(execution.cost_usd),
            currency="USD",
            on=_day(execution.started_at, execution.created_at),
            organization_id=org_id,
        )
    for run in await session.scalars(scoped_select(DiscoveryRun, workspace_id)):
        if not run.estimated_cost_usd:
            continue
        added += _put(
            session,
            existing,
            workspace_id,
            source_type="discovery_run",
            source_id=run.id,
            category=CostCategory.DISCOVERY.value,
            amount=Decimal(run.estimated_cost_usd),
            currency="USD",
            on=run.created_at.date(),
        )
    logs = await session.scalars(
        scoped_select(CommunicationLog, workspace_id).where(
            CommunicationLog.direction == Direction.OUTBOUND.value,
            CommunicationLog.status.in_(SENT_STATUSES),
            CommunicationLog.channel.in_(["email", "whatsapp", "sms"]),
        )
    )
    for log in logs:
        if (log.provider or "") in FREE_PROVIDERS:
            continue
        if log.channel == "email":
            amount, currency = Decimal(str(settings.email_cost_usd)), "USD"
        elif log.channel == "whatsapp":
            amount, currency = Decimal(str(settings.whatsapp_cost_inr)), "INR"
        else:
            amount, currency = Decimal(str(log.data.get("cost_inr", 0))), "INR"
        added += _put(
            session,
            existing,
            workspace_id,
            source_type="communication_log",
            source_id=log.id,
            category=log.channel,
            amount=amount,
            currency=currency,
            on=_day(log.sent_at, log.occurred_at),
            organization_id=log.organization_id,
            campaign_id=log.campaign_id,
        )
    for call in await session.scalars(
        scoped_select(Call, workspace_id).where(Call.duration_seconds.is_not(None))
    ):
        minutes = Decimal(call.duration_seconds or 0) / Decimal(60)
        added += _put(
            session,
            existing,
            workspace_id,
            source_type="call",
            source_id=call.id,
            category=CostCategory.VOICE.value,
            amount=(minutes * Decimal(str(settings.voice_cost_inr_per_minute))).quantize(
                Decimal("0.0001")
            ),
            currency="INR",
            on=_day(call.started_at, call.created_at),
            organization_id=call.organization_id,
            campaign_id=call.campaign_id,
        )
    await session.flush()
    return added


async def qualified_organizations(session: AsyncSession, workspace_id: uuid.UUID) -> set[uuid.UUID]:
    """Organizations whose lead ever reached Interested or later."""
    now_at = select(Lead.organization_id).where(
        Lead.workspace_id == workspace_id, Lead.stage.in_(QUALIFIED_STAGES)
    )
    ever = (
        select(Lead.organization_id)
        .join(LeadActivity, LeadActivity.lead_id == Lead.id)
        .where(Lead.workspace_id == workspace_id, LeadActivity.to_stage.in_(QUALIFIED_STAGES))
    )
    return set(await session.scalars(now_at)) | set(await session.scalars(ever))


async def summary(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    """Totals per currency and category, and the cost per qualified prospect and per client."""
    statement = scoped_select(CostEntry, workspace_id)
    if start:
        statement = statement.where(CostEntry.occurred_on >= start)
    if end:
        statement = statement.where(CostEntry.occurred_on <= end)
    rows = list(await session.scalars(statement))
    by_currency: dict[str, Decimal] = defaultdict(Decimal)
    by_category: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    by_day: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for row in rows:
        by_currency[row.currency] += row.amount
        by_category[(row.category, row.currency)] += row.amount
        by_day[(row.occurred_on.isoformat(), row.currency)] += row.amount
    qualified = len(await qualified_organizations(session, workspace_id))
    clients = (
        await session.scalar(
            select(func.count()).where(
                Client.workspace_id == workspace_id, Client.reverted_at.is_(None)
            )
        )
        or 0
    )

    def per(total: Decimal, count: int) -> str | None:
        return str((total / count).quantize(Decimal("0.01"))) if count else None

    return {
        "currencies": [
            {
                "currency": currency,
                "total": str(total.quantize(Decimal("0.0001"))),
                "per_qualified_prospect": per(total, qualified),
                "per_client": per(total, int(clients)),
            }
            for currency, total in sorted(by_currency.items())
        ],
        "by_category": [
            {"category": c, "currency": cur, "total": str(v.quantize(Decimal("0.0001")))}
            for (c, cur), v in sorted(by_category.items())
        ],
        "by_day": [
            {"day": d, "currency": cur, "total": str(v.quantize(Decimal("0.0001")))}
            for (d, cur), v in sorted(by_day.items())
        ],
        "qualified_prospects": qualified,
        "clients": int(clients),
        "note": "Totals are per currency; no conversion is made.",
    }


register_merge_handler(MoveRowsMergeHandler(CostEntry))
