"""Notification delivery (12E): reach the owner reliably.

``notify`` creates one notification per workspace member (or the given users) and decides, from
each user's preferences (``notification_preferences``, defaults when unset), how it travels:

* in the app, always, from ``deliver_after`` (now unless deferred);
* by email to the owner's address when email is on and the urgency reaches
  ``email_min_urgency``. Inside the user's quiet hours anything below high urgency is deferred to
  the end of quiet hours (so is its in-app appearance); several deferred notifications due
  together go out as one digest when ``digest`` is on.

Owner emails are not outreach: they bypass prospect suppression and the send policy and go out
through ``dispatch.send_owner_email`` (NOTIFY_EMAIL_PROVIDER).

Creating a notification only flushes. After the caller commits, ``flush_pending(session)`` pushes
the due ones to open pages (``notification.created``, 12D) and queues the ``deliver_notifications``
job for the emails. The worker also runs ``deliver`` every five minutes for deferred ones.
"""

from __future__ import annotations

import html
import logging
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.integrations.email.base import EmailSendError
from app.models.intervention import URGENCY_RANK
from app.models.notification import EmailStatus, Notification, NotificationPreference
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.services import dispatch, realtime

logger = logging.getLogger(__name__)

DELIVER_NOTIFICATIONS_JOB = "deliver_notifications"
PENDING_KEY = "pending_notifications"


def now() -> datetime:
    return datetime.now(UTC)


def default_preferences(user_id: uuid.UUID) -> NotificationPreference:
    return NotificationPreference(
        user_id=user_id,
        email_enabled=True,
        email_address=None,
        email_min_urgency="normal",
        quiet_start_hour=21,
        quiet_end_hour=8,
        timezone="Asia/Kolkata",
        digest=True,
    )


async def preferences_for(session: AsyncSession, user_id: uuid.UUID) -> NotificationPreference:
    found = await session.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user_id)
    )
    return found or default_preferences(user_id)


def quiet_until(when: datetime, prefs: NotificationPreference) -> datetime | None:
    """The end of the quiet period ``when`` falls in, or None outside quiet hours."""
    start, end = prefs.quiet_start_hour, prefs.quiet_end_hour
    if start == end:
        return None
    here = when.astimezone(ZoneInfo(prefs.timezone))
    hour = here.hour
    quiet = (start <= hour or hour < end) if start > end else (start <= hour < end)
    if not quiet:
        return None
    ends = here.replace(hour=end, minute=0, second=0, microsecond=0)
    if ends <= here:
        ends += timedelta(days=1)
    return ends.astimezone(UTC)


async def members(session: AsyncSession, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.created_at)
        )
    )


async def notify(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    kind: str,
    title: str,
    body: str = "",
    link: str | None = None,
    urgency: str = "normal",
    organization_id: uuid.UUID | None = None,
    intervention_id: uuid.UUID | None = None,
    demo_id: uuid.UUID | None = None,
    deliver_after: datetime | None = None,
    user_ids: list[uuid.UUID] | None = None,
    data: dict[str, Any] | None = None,
    at: datetime | None = None,
) -> list[Notification]:
    """Create the notifications (see the module notes). Flushes; call ``flush_pending`` after the
    commit."""
    when = at or now()
    created: list[Notification] = []
    for user_id in user_ids or await members(session, workspace_id):
        prefs = await preferences_for(session, user_id)
        due = deliver_after or when
        if deliver_after is None and URGENCY_RANK.get(urgency, 1) < URGENCY_RANK["high"]:
            due = quiet_until(when, prefs) or when
        if not prefs.email_enabled or URGENCY_RANK.get(urgency, 1) < URGENCY_RANK.get(
            prefs.email_min_urgency, 1
        ):
            email = EmailStatus.SKIPPED.value
        elif due > when:
            email = EmailStatus.DEFERRED.value
        else:
            email = EmailStatus.PENDING.value
        row = Notification(
            workspace_id=workspace_id,
            user_id=user_id,
            organization_id=organization_id,
            intervention_id=intervention_id,
            demo_id=demo_id,
            kind=kind,
            title=title[:300],
            body=body,
            link=link,
            urgency=urgency,
            deliver_after=due,
            email_status=email,
            data=data or {},
        )
        session.add(row)
        created.append(row)
    await session.flush()
    session.info.setdefault(PENDING_KEY, []).extend(created)
    return created


async def flush_pending(session: AsyncSession) -> dict[str, int]:
    """After commit: push the due notifications and queue their emails."""
    from app.services.jobs import enqueue_job

    pending: list[Notification] = session.info.pop(PENDING_KEY, [])
    if not pending:
        return {"pushed": 0, "queued": 0}
    moment = now()
    pushed = 0
    for row in pending:
        if row.deliver_after <= moment and row.pushed_at is None:
            await push(row)
            row.pushed_at = moment
            pushed += 1
    await session.commit()
    emails = [r for r in pending if r.email_status == EmailStatus.PENDING.value]
    by_workspace: dict[uuid.UUID, list[str]] = defaultdict(list)
    for row in emails:
        by_workspace[row.workspace_id].append(str(row.id))
    for workspace_id, ids in by_workspace.items():
        try:
            await enqueue_job(session, workspace_id, DELIVER_NOTIFICATIONS_JOB, {"ids": ids})
        except Exception as exc:  # the periodic run picks them up
            logger.warning("could not queue notification emails", extra={"error": str(exc)})
    return {"pushed": pushed, "queued": len(emails)}


async def push(row: Notification) -> None:
    await realtime.publish(
        realtime.NOTIFICATION_CREATED,
        {
            "id": str(row.id),
            "kind": row.kind,
            "title": row.title,
            "urgency": row.urgency,
            "link": row.link,
        },
        user_id=row.user_id,
    )


def _link(row: Notification, settings: Settings) -> str | None:
    return f"{settings.app_base_url.rstrip('/')}{row.link}" if row.link else None


def _text(rows: list[Notification], settings: Settings) -> str:
    parts = []
    for row in rows:
        lines = [f"{row.title} ({row.urgency} urgency)"]
        if row.body:
            lines.append(row.body)
        if link := _link(row, settings):
            lines.append(link)
        parts.append("\n".join(lines))
    footer = "You get these emails because you own this ClientOS workspace. Change them under "
    footer += f"Settings > Notifications: {settings.app_base_url.rstrip('/')}/settings"
    return "\n\n".join([*parts, "--", footer])


def _html(rows: list[Notification], settings: Settings) -> str:
    items = []
    for row in rows:
        link = _link(row, settings)
        title = html.escape(row.title)
        if link:
            title = f'<a href="{html.escape(link)}">{title}</a>'
        body = html.escape(row.body).replace("\n", "<br>")
        items.append(f"<p><strong>{title}</strong><br>{body}</p>")
    return (
        '<!DOCTYPE html><html><body style="font-family:Arial,sans-serif;font-size:14px">'
        + "".join(items)
        + '<p style="font-size:12px;color:#666">Notification settings are under Settings in '
        "ClientOS.</p></body></html>"
    )


async def deliver(
    session: AsyncSession,
    *,
    ids: list[uuid.UUID] | None = None,
    at: datetime | None = None,
    settings: Settings | None = None,
) -> dict[str, int]:
    """Email the given pending notifications, or (no ids) every deferred one now due, and push
    deferred ones that became due. Commits."""
    settings = settings or get_settings()
    moment = at or now()
    if ids:
        statement = select(Notification).where(
            Notification.id.in_(ids), Notification.email_status == EmailStatus.PENDING.value
        )
    else:
        statement = select(Notification).where(
            Notification.deliver_after <= moment,
            or_(
                Notification.email_status.in_(
                    [EmailStatus.DEFERRED.value, EmailStatus.PENDING.value]
                ),
                Notification.pushed_at.is_(None),
            ),
        )
    rows = list(await session.scalars(statement.order_by(Notification.created_at)))
    pushed = 0
    for row in rows:
        if row.pushed_at is None and row.deliver_after <= moment:
            await push(row)
            row.pushed_at = moment
            pushed += 1
    to_email = [
        r
        for r in rows
        if r.email_status in (EmailStatus.PENDING.value, EmailStatus.DEFERRED.value)
        and r.deliver_after <= moment
    ]
    by_user: dict[uuid.UUID, list[Notification]] = defaultdict(list)
    for row in to_email:
        by_user[row.user_id].append(row)
    sent = failed = 0
    for user_id, batch in by_user.items():
        user = await session.get(User, user_id)
        prefs = await preferences_for(session, user_id)
        address = prefs.email_address or (user.email if user else None)
        groups = [batch] if prefs.digest and len(batch) > 1 else [[r] for r in batch]
        for group in groups:
            subject = (
                f"[ClientOS] {group[0].title}"
                if len(group) == 1
                else f"[ClientOS] {len(group)} updates need your attention"
            )
            try:
                if not address:
                    raise EmailSendError("The user has no email address.", permanent=True)
                await dispatch.send_owner_email(
                    to=address,
                    subject=subject[:200],
                    text=_text(group, settings),
                    html=_html(group, settings),
                    settings=settings,
                )
                for row in group:
                    row.email_status = EmailStatus.SENT.value
                    row.emailed_at = moment
                sent += len(group)
            except Exception as exc:
                for row in group:
                    row.email_status = EmailStatus.FAILED.value
                    row.email_error = str(exc)[:500]
                failed += len(group)
                logger.warning("owner email failed", extra={"error": str(exc)[:200]})
    await session.commit()
    return {"pushed": pushed, "emailed": sent, "failed": failed}
