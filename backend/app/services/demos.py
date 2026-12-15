"""Demos (12G): record a demo the owner agreed, remind them, hand them a calendar file.

Scheduling a demo moves the lead to Demo scheduled (from Contacted, Replied, Interested or Human
intervention required), resolves the intervention it came from (outcome ``demo_scheduled``), and
schedules a reminder notification ``DEMO_REMINDER_HOURS`` before it (shown and emailed then; right
away when the demo is sooner). Rescheduling or cancelling replaces the reminder and bumps the
calendar SEQUENCE so calendar apps update the event they imported.

``ics`` renders an RFC 5545 calendar file (one VEVENT, UTC times, folded lines). It is only a
file for the owner to import: nothing is sent to the organization from here.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.models.demo import Demo, DemoMode, DemoStatus
from app.models.intervention import ACTIVE_STATUSES
from app.models.lead import Lead
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.user import User
from app.services import conversations, interventions, notify
from app.services.lead_stages import LeadStage
from app.services.merge import MoveRowsMergeHandler, register_merge_handler

S = LeadStage
SCHEDULE_FROM = {
    S.CONTACTED.value,
    S.REPLIED.value,
    S.INTERESTED.value,
    S.HUMAN_INTERVENTION.value,
}
REMINDER = "demo_reminder"


def now() -> datetime:
    return notify.now()


def _aware(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


async def _remind(session: AsyncSession, demo: Demo, org: Organization, settings: Settings) -> None:
    """Replace the demo's pending reminder."""
    await session.execute(
        delete(Notification).where(
            Notification.demo_id == demo.id,
            Notification.kind == REMINDER,
            Notification.pushed_at.is_(None),
            Notification.emailed_at.is_(None),
        )
    )
    if demo.status != DemoStatus.SCHEDULED.value:
        demo.reminder_at = None
        return
    at = demo.scheduled_at - timedelta(hours=settings.demo_reminder_hours)
    at = max(at, now())
    demo.reminder_at = at
    local = demo.scheduled_at.strftime("%d %b %Y %H:%M UTC")
    await notify.notify(
        session,
        demo.workspace_id,
        kind=REMINDER,
        title=f"Demo with {org.name} on {local}",
        body=" ".join(
            x
            for x in (
                f"{demo.duration_minutes} minutes, {demo.mode.replace('_', ' ')}.",
                f"Where: {demo.location}." if demo.location else "",
                demo.notes or "",
            )
            if x
        ),
        link=f"/leads?organization={org.id}",
        urgency="high",
        organization_id=org.id,
        demo_id=demo.id,
        deliver_after=at,
    )


def _check(scheduled_at: datetime, duration: int, mode: str) -> None:
    if mode not in {m.value for m in DemoMode}:
        raise AppError("invalid_mode", "Mode must be online, in_person or phone.", 422)
    if not 10 <= duration <= 480:
        raise AppError("invalid_duration", "Duration must be 10 to 480 minutes.", 422)
    if _aware(scheduled_at) < now() - timedelta(minutes=5):
        raise AppError("demo_in_past", "The demo time is in the past.", 422)


async def schedule(
    session: AsyncSession,
    org: Organization,
    user: User,
    *,
    scheduled_at: datetime,
    duration_minutes: int,
    mode: str,
    location: str | None,
    notes: str | None,
    contact_id: uuid.UUID | None,
    intervention_id: uuid.UUID | None,
    settings: Settings,
) -> tuple[Demo, dict[str, Any]]:
    """Create the demo (see the module notes). Flushes."""
    _check(scheduled_at, duration_minutes, mode)
    if contact_id is not None:
        contact = await session.get(OrganizationContact, contact_id)
        if contact is None or contact.organization_id != org.id:
            raise AppError("contact_not_found", "That contact is not in this organization.", 404)
    lead = await session.scalar(
        select(Lead).where(Lead.organization_id == org.id, Lead.archived_at.is_(None))
    )
    intervention = None
    if intervention_id is not None:
        intervention = await interventions.get(session, org.workspace_id, intervention_id)
        if intervention.organization_id != org.id:
            raise AppError("intervention_not_found", "Intervention not found.", 404)
    demo = Demo(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        lead_id=lead.id if lead else None,
        contact_id=contact_id,
        intervention_id=intervention_id,
        scheduled_at=_aware(scheduled_at).astimezone(UTC),
        duration_minutes=duration_minutes,
        mode=mode,
        location=(location or "").strip() or None,
        notes=(notes or "").strip() or None,
        status=DemoStatus.SCHEDULED.value,
        sequence=0,
        created_by_id=user.id,
    )
    session.add(demo)
    await session.flush()
    moved = await conversations.move_lead(
        session,
        org,
        S.DEMO_SCHEDULED.value,
        None,
        only_from=SCHEDULE_FROM,
        actor_id=user.id,
        data={"demo_id": str(demo.id)},
    )
    if intervention is not None and intervention.status in ACTIVE_STATUSES:
        await interventions.resolve(
            session, intervention, user, outcome="demo_scheduled", note="Demo scheduled."
        )
    await _remind(session, demo, org, settings)
    return demo, moved


async def update(
    session: AsyncSession,
    demo: Demo,
    *,
    changes: dict[str, Any],
    settings: Settings,
) -> Demo:
    """Reschedule, edit or set the status. Flushes."""
    if demo.status != DemoStatus.SCHEDULED.value and changes.get("status") in (
        None,
        demo.status,
    ):
        raise AppError("demo_closed", f"This demo is {demo.status}.", 409)
    if "status" in changes and changes["status"] not in {s.value for s in DemoStatus}:
        raise AppError("invalid_status", "Unknown demo status.", 422)
    scheduled_at = _aware(changes.get("scheduled_at") or demo.scheduled_at)
    duration = changes.get("duration_minutes") or demo.duration_minutes
    mode = changes.get("mode") or demo.mode
    if {"scheduled_at", "duration_minutes", "mode"} & changes.keys():
        _check(scheduled_at, duration, mode)
    calendar_change = False
    for key in ("scheduled_at", "duration_minutes", "mode", "location", "notes", "status"):
        if key in changes and changes[key] is not None:
            value = changes[key]
            if key == "scheduled_at":
                value = _aware(value).astimezone(UTC)
            if getattr(demo, key) != value:
                setattr(demo, key, value)
                calendar_change = True
    if calendar_change:
        demo.sequence += 1
    org = await session.get(Organization, demo.organization_id)
    assert org is not None
    await _remind(session, demo, org, settings)
    await session.flush()
    return demo


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    """Lines longer than 75 octets continue on the next line after a space (RFC 5545 3.1)."""
    raw = line.encode("utf-8")
    if len(raw) <= 75:
        return line
    parts: list[str] = []
    current = b""
    for char in line:
        encoded = char.encode("utf-8")
        if len(current) + len(encoded) > (75 if not parts else 74):
            parts.append(current.decode("utf-8"))
            current = b""
        current += encoded
    parts.append(current.decode("utf-8"))
    return "\r\n ".join(parts)


def _stamp(when: datetime) -> str:
    return _aware(when).astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def ics(demo: Demo, org: Organization, contact: OrganizationContact | None) -> str:
    start = demo.scheduled_at
    end = start + timedelta(minutes=demo.duration_minutes)
    description = [f"Demo for {org.name}."]
    if contact is not None:
        who = ", ".join(x for x in (contact.name, contact.role, contact.email, contact.phone) if x)
        if who:
            description.append(f"Contact: {who}.")
    if demo.notes:
        description.append(demo.notes)
    location = demo.location or {
        DemoMode.ONLINE.value: "Online",
        DemoMode.PHONE.value: "Phone call",
        DemoMode.IN_PERSON.value: org.address or org.city or "In person",
    }.get(demo.mode, "")
    cancelled = demo.status == DemoStatus.CANCELLED.value
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ClientOS AI//Demos//EN",
        "CALSCALE:GREGORIAN",
        f"METHOD:{'CANCEL' if cancelled else 'PUBLISH'}",
        "BEGIN:VEVENT",
        f"UID:demo-{demo.id}@clientos",
        f"DTSTAMP:{_stamp(now())}",
        f"DTSTART:{_stamp(start)}",
        f"DTEND:{_stamp(end)}",
        f"SEQUENCE:{demo.sequence}",
        f"STATUS:{'CANCELLED' if cancelled else 'CONFIRMED'}",
        f"SUMMARY:{_escape(f'Demo: {org.name}')}",
        f"DESCRIPTION:{_escape(' '.join(description))}",
        f"LOCATION:{_escape(location)}",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "DESCRIPTION:Demo reminder",
        "TRIGGER:-PT30M",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
    ]
    return "\r\n".join(_fold(line) for line in lines) + "\r\n"


register_merge_handler(MoveRowsMergeHandler(Demo))
