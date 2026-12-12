"""WhatsApp message templates (10B): the catalog, sync, submission and filling a draft's template.

A business-initiated WhatsApp message (outside the 24-hour service window) must be an approved
template. Templates live with the provider (Meta reviews them); this module keeps a copy per
workspace channel:

* ``sync`` lists the provider's templates and updates the copy (the ``sync_whatsapp_templates``
  job); ``apply_status`` takes Meta's template status webhooks.
* ``submit`` sends a new template for review: lowercase name, a body whose ``{{1}}``..``{{n}}`` are
  numbered from 1 without gaps, one variable source per placeholder.
* ``attach`` maps a draft to a template: each placeholder's value comes from its variable source
  (``VARIABLE_SOURCES``) or from values the owner gives. Values are one line (Meta refuses new
  lines, tabs and long runs of spaces in parameters). Choosing a template changes what is sent, so
  an approved draft goes back to pending approval.

Cost: Meta charges per delivered template message by category (marketing, utility,
authentication) and the recipient's country; ``cost_note`` records it for each template.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.whatsapp.base import (
    TemplateDraft,
    TemplateMessage,
    WhatsAppError,
    get_template_manager,
)
from app.integrations.whatsapp.base import TemplateStatus as RemoteStatus
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import CommunicationChannel
from app.models.message_draft import DraftStatus, MessageDraft
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.whatsapp import TemplateCategory, TemplateStatus, WhatsAppTemplate
from app.services.tenancy import scoped_select

NAME = re.compile(r"^[a-z0-9_]{1,512}$")
PLACEHOLDER = re.compile(r"\{\{\s*(\d+)\s*\}\}")
MAX_PARAM_CHARS = 1024

VARIABLE_SOURCES: dict[str, str] = {
    "contact_name": "The contact's name (else 'there')",
    "organization_name": "The organization's name",
    "city": "The organization's city",
    "sender_name": "The channel's sender name",
    "sender_company": "Your company name (from company knowledge)",
    "message": "The draft text, on one line",
    "custom": "A value you type when choosing the template",
}

COST_NOTES = {
    TemplateCategory.MARKETING.value: (
        "Marketing template: Meta charges for each delivered message at the marketing rate for "
        "the recipient's country (the highest rate; check Meta's current rate card for India)."
    ),
    TemplateCategory.UTILITY.value: (
        "Utility template: charged per delivered message at the utility rate; free when sent "
        "inside an open customer service window."
    ),
    TemplateCategory.AUTHENTICATION.value: (
        "Authentication template: charged per delivered message at the authentication rate."
    ),
}


def cost_note(category: str) -> str:
    return COST_NOTES.get(category, "Charged per delivered message; check Meta's rate card.")


def placeholders(body: str) -> list[int]:
    return sorted({int(n) for n in PLACEHOLDER.findall(body)})


def one_line(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()[:MAX_PARAM_CHARS]


def render(body: str, params: list[str]) -> str:
    def value(match: re.Match[str]) -> str:
        index = int(match.group(1)) - 1
        return params[index] if 0 <= index < len(params) else match.group(0)

    return PLACEHOLDER.sub(value, body)


def message_for(template: WhatsAppTemplate, params: list[str]) -> TemplateMessage:
    return TemplateMessage(name=template.name, language=template.language, params=list(params))


def problems(template: WhatsAppTemplate, params: list[str]) -> list[str]:
    """Why this template cannot be sent with these values; empty when it can."""
    found = []
    if template.status != TemplateStatus.APPROVED.value:
        found.append(f"The template {template.name} is {template.status}, not approved.")
    needed = len(placeholders(template.body))
    if len(params) != needed:
        found.append(f"The template needs {needed} values; {len(params)} are filled.")
    elif any(not p.strip() for p in params):
        found.append("A template value is empty.")
    return found


async def whatsapp_channel(
    session: AsyncSession, workspace_id: uuid.UUID, channel_id: uuid.UUID | None = None
) -> CommunicationChannel:
    statement = scoped_select(CommunicationChannel, workspace_id).where(
        CommunicationChannel.kind == "whatsapp"
    )
    if channel_id is not None:
        statement = statement.where(CommunicationChannel.id == channel_id)
    channel = await session.scalar(statement.order_by(CommunicationChannel.created_at))
    if channel is None:
        raise AppError("no_whatsapp_channel", "Set up a WhatsApp channel first.", 404)
    return channel


def _manager(channel: CommunicationChannel, settings: Settings) -> Any:
    manager = get_template_manager(channel.provider, settings)
    if manager is None:
        raise AppError(
            "provider_not_set_up",
            f"The channel's provider ({channel.provider}) does not manage templates.",
            409,
        )
    return manager


def _provider_error(exc: WhatsAppError) -> AppError:
    return AppError("provider_error", f"WhatsApp provider: {exc}", 502)


# --- sync and submit ----------------------------------------------------------------------------


async def sync(
    session: AsyncSession, channel: CommunicationChannel, settings: Settings
) -> dict[str, int]:
    """Bring the copy in line with the provider. Flushes, no commit."""
    try:
        remote = await _manager(channel, settings).list_templates()
    except WhatsAppError as exc:
        raise _provider_error(exc) from exc
    now = datetime.now(UTC)
    rows = {
        (t.name, t.language): t
        for t in await session.scalars(
            scoped_select(WhatsAppTemplate, channel.workspace_id).where(
                WhatsAppTemplate.channel_id == channel.id
            )
        )
    }
    counts = {"added": 0, "updated": 0, "missing": 0}
    seen = set()
    for item in remote:
        key = (item.name, item.language)
        seen.add(key)
        row = rows.get(key)
        if row is None:
            row = WhatsAppTemplate(
                workspace_id=channel.workspace_id,
                channel_id=channel.id,
                name=item.name,
                language=item.language,
                category=item.category,
                cost_note=cost_note(item.category),
                variables=["custom"] * len(placeholders(item.body)),
            )
            session.add(row)
            counts["added"] += 1
        elif (row.status, row.body, row.category) != (item.status, item.body, item.category):
            counts["updated"] += 1
        row.status = item.status
        row.body = item.body
        row.category = item.category
        row.provider_template_id = item.provider_template_id or row.provider_template_id
        row.rejection_reason = item.rejection_reason
        row.last_synced_at = now
        if len(row.variables) != len(placeholders(row.body)):
            row.variables = (row.variables + ["custom"] * 20)[: len(placeholders(row.body))]
    for key, row in rows.items():
        if key not in seen and row.status != TemplateStatus.MISSING.value:
            row.status = TemplateStatus.MISSING.value
            row.last_synced_at = now
            counts["missing"] += 1
    await session.flush()
    return counts


def check_template(name: str, body: str, variables: list[str], category: str) -> None:
    if not NAME.match(name):
        raise AppError(
            "invalid_template", "Template names use lowercase letters, digits and _ only.", 422
        )
    try:
        TemplateCategory(category)
    except ValueError:
        raise AppError("invalid_template", f"Unknown category {category}.", 422) from None
    numbers = placeholders(body)
    if numbers != list(range(1, len(numbers) + 1)):
        raise AppError(
            "invalid_template", "Placeholders must be {{1}}, {{2}}, ... without gaps.", 422
        )
    if len(variables) != len(numbers):
        raise AppError(
            "invalid_template",
            f"The body has {len(numbers)} placeholders; give one variable source for each.",
            422,
        )
    unknown = [v for v in variables if v not in VARIABLE_SOURCES]
    if unknown:
        raise AppError("invalid_template", f"Unknown variable sources: {', '.join(unknown)}.", 422)


async def submit(
    session: AsyncSession,
    channel: CommunicationChannel,
    settings: Settings,
    *,
    name: str,
    language: str,
    category: str,
    body: str,
    variables: list[str],
    examples: list[str],
) -> WhatsAppTemplate:
    """Submit a template for review and keep it as pending. Flushes, no commit."""
    body = body.strip()
    check_template(name, body, variables, category)
    if len(examples) != len(variables) or any(not e.strip() for e in examples):
        raise AppError("invalid_template", "Give one example value for each placeholder.", 422)
    existing = await session.scalar(
        scoped_select(WhatsAppTemplate, channel.workspace_id).where(
            WhatsAppTemplate.channel_id == channel.id,
            WhatsAppTemplate.name == name,
            WhatsAppTemplate.language == language,
        )
    )
    if existing is not None:
        raise AppError("template_exists", "A template with this name and language exists.", 409)
    try:
        remote = await _manager(channel, settings).submit_template(
            TemplateDraft(name, language, category, body, [one_line(e) for e in examples])
        )
    except WhatsAppError as exc:
        raise _provider_error(exc) from exc
    row = WhatsAppTemplate(
        workspace_id=channel.workspace_id,
        channel_id=channel.id,
        name=name,
        language=language,
        category=category,
        status=remote.status,
        body=body,
        variables=variables,
        provider_template_id=remote.provider_template_id,
        cost_note=cost_note(category),
        submitted_at=datetime.now(UTC),
    )
    session.add(row)
    await session.flush()
    return row


async def apply_status(session: AsyncSession, update: RemoteStatus) -> int:
    """A template status webhook (approved, rejected, paused, ...). Returns the rows changed."""
    statement = select(WhatsAppTemplate)
    if update.provider_template_id:
        statement = statement.where(
            WhatsAppTemplate.provider_template_id == update.provider_template_id
        )
    else:
        statement = statement.where(
            WhatsAppTemplate.name == update.name, WhatsAppTemplate.language == update.language
        )
    changed = 0
    for row in await session.scalars(statement):
        row.status = update.status
        row.rejection_reason = update.reason if update.status == "rejected" else None
        row.last_synced_at = datetime.now(UTC)
        changed += 1
    await session.flush()
    return changed


# --- drafts -------------------------------------------------------------------------------------


@dataclass
class Filled:
    params: list[str]
    preview: str
    problems: list[str]


async def values_for(
    session: AsyncSession,
    draft: MessageDraft,
    template: WhatsAppTemplate,
    given: list[str | None] | None = None,
) -> list[str]:
    """One value per placeholder: the owner's value when given, else the variable's source."""
    org = await session.get(Organization, draft.organization_id)
    contact = await session.get(OrganizationContact, draft.contact_id) if draft.contact_id else None
    channel = await session.get(CommunicationChannel, template.channel_id)
    sources = {
        "contact_name": (contact.name if contact and contact.name else "there"),
        "organization_name": org.name if org else "",
        "city": (org.city or "") if org else "",
        "sender_name": (channel.sender_name or "") if channel else "",
        "sender_company": str((draft.lint or {}).get("company") or ""),
        "message": draft.body,
        "custom": "",
    }
    given = given or []
    values = []
    for index, variable in enumerate(template.variables):
        mine = given[index] if index < len(given) else None
        values.append(one_line(mine if mine is not None else sources.get(variable, "")))
    return values


async def fill(
    session: AsyncSession,
    draft: MessageDraft,
    template: WhatsAppTemplate,
    given: list[str | None] | None = None,
) -> Filled:
    params = await values_for(session, draft, template, given)
    return Filled(params, render(template.body, params), problems(template, params))


async def attach(
    session: AsyncSession,
    draft: MessageDraft,
    template: WhatsAppTemplate | None,
    given: list[str | None] | None = None,
) -> Filled | None:
    """Set (or with None, clear) the draft's template. Flushes, no commit."""
    if not draft.is_current:
        raise AppError("not_current", "A newer version of this draft exists.", 409)
    if draft.channel != "whatsapp":
        raise AppError("wrong_channel", "Only WhatsApp drafts use templates.", 422)
    if draft.status not in (
        DraftStatus.DRAFT.value,
        DraftStatus.PENDING_APPROVAL.value,
        DraftStatus.APPROVED.value,
    ):
        raise AppError("draft_locked", f"A {draft.status} draft cannot change.", 409)
    filled = None
    if template is None:
        draft.whatsapp_template_id = None
        draft.template_params = []
    else:
        if template.workspace_id != draft.workspace_id:
            raise AppError("template_not_found", "Template not found.", 404)
        filled = await fill(session, draft, template, given)
        draft.whatsapp_template_id = template.id
        draft.template_params = filled.params
    if draft.status == DraftStatus.APPROVED.value:
        # What will be sent changed: it needs approving again.
        draft.status = DraftStatus.PENDING_APPROVAL.value
        draft.approved_at = None
        draft.approved_by_id = None
        target = await session.get(CampaignTarget, draft.target_id) if draft.target_id else None
        if target is not None and target.status == TargetStatus.APPROVED.value:
            target.status = TargetStatus.DRAFTED.value
    await session.flush()
    return filled


async def refill(session: AsyncSession, draft: MessageDraft) -> None:
    """After an edit: recompute the values that come from the draft and its records; keep the
    owner's typed (``custom``) values. Flushes, no commit."""
    if draft.whatsapp_template_id is None:
        return
    template = await session.get(WhatsAppTemplate, draft.whatsapp_template_id)
    if template is None:
        return
    old = list(draft.template_params or [])
    given: list[str | None] = [
        (old[i] if i < len(old) else None) if variable == "custom" else None
        for i, variable in enumerate(template.variables)
    ]
    draft.template_params = await values_for(session, draft, template, given)
    await session.flush()
