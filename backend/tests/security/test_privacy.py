"""Data protection and privacy (15C): message bodies are encrypted at rest with rotatable keys,
a contact can be exported and erased (the suppression stays), declined organizations are purged
after the retention period, and logs carry no personal data or message bodies."""

import io
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core import crypto
from app.core.logging import JsonFormatter, RedactingFilter, redact
from app.core.permissions import Role
from app.models.audit_log import AuditLog
from app.models.communication import CommunicationLog, ConversationSession
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.suppression_record import SuppressionRecord
from app.services import consent, privacy
from tests.security.test_permissions import client, team  # noqa: F401

BODY = "Please call me on +919876543210 about the fee tool, my email is rao@sunrise.example.in"


@pytest.fixture
async def person(db_session, team):  # noqa: F811
    ws = team.workspace.id
    org = Organization(workspace_id=ws, name="Sunrise School", normalized_name="sunrise school")
    db_session.add(org)
    await db_session.flush()
    contact = OrganizationContact(
        workspace_id=ws,
        organization_id=org.id,
        name="Mr Rao",
        role="Principal",
        email="rao@sunrise.example.in",
        phone="+919876543210",
        email_opt_in=True,
    )
    db_session.add(contact)
    await db_session.flush()
    conversation = ConversationSession(
        workspace_id=ws,
        organization_id=org.id,
        contact_id=contact.id,
        summary="Mr Rao asked about fees.",
        memory={"facts": ["Mr Rao prefers calls"]},
    )
    db_session.add(conversation)
    await db_session.flush()
    log = CommunicationLog(
        workspace_id=ws,
        organization_id=org.id,
        contact_id=contact.id,
        session_id=conversation.id,
        channel="email",
        direction="inbound",
        status="received",
        address="rao@sunrise.example.in",
        subject="Re: fees",
        body=BODY,
    )
    draft = MessageDraft(
        workspace_id=ws,
        organization_id=org.id,
        contact_id=contact.id,
        channel="email",
        subject="Fees",
        body="Dear Mr Rao, ...",
    )
    db_session.add_all([log, draft])
    await db_session.commit()
    return org, contact, log, draft


# --- Encryption ---------------------------------------------------------------------------------


async def test_message_bodies_are_encrypted_at_rest(db_session, person):
    _, _, log, _ = person
    log_id = log.id
    raw = await db_session.scalar(
        text("SELECT body FROM communication_logs WHERE id = :id"), {"id": log.id}
    )
    assert raw.startswith(crypto.PREFIX) and "Rao" not in raw
    db_session.expire_all()
    assert (await db_session.get(CommunicationLog, log_id)).body == BODY


def test_key_rotation():
    old, new = crypto.new_key(), crypto.new_key()
    token = crypto.encrypt("secret text", (old,))
    # After rotation the new key comes first; old tokens still read.
    assert crypto.decrypt(token, (new, old)) == "secret text"
    rotated = crypto.rotate(token, (new, old))
    assert crypto.decrypt(rotated, (new,)) == "secret text"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(token, (new,))
    # Plaintext from before encryption reads as is and is encrypted by rotation.
    assert crypto.decrypt("legacy", (new,)) == "legacy"
    assert crypto.decrypt(crypto.rotate("legacy", (new,)), (new,)) == "legacy"


def test_production_requires_keys():
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError, match="FIELD_ENCRYPTION_KEYS"):
        Settings(app_env="production", jwt_secret="x" * 40, field_encryption_keys="")


# --- Export and erasure -------------------------------------------------------------------------


async def test_export_contains_the_contacts_data(client, team, person):  # noqa: F811
    org, contact, _, _ = person
    url = f"/organizations/{org.id}/contacts/{contact.id}/export"
    resp = await client.get(url, headers=team.headers[Role.ADMIN])
    assert resp.status_code == 200
    assert resp.headers["content-disposition"].startswith("attachment")
    data = resp.json()
    assert data["contact"]["email"] == "rao@sunrise.example.in"
    assert data["messages"][0]["body"] == BODY
    assert data["drafts"][0]["body"] == "Dear Mr Rao, ..."
    assert data["conversations"][0]["summary"] == "Mr Rao asked about fees."
    # Sales and viewers may not export.
    for role in (Role.SALES, Role.VIEWER):
        assert (await client.get(url, headers=team.headers[role])).status_code == 403


async def test_erasure_removes_personal_fields_but_keeps_suppression(
    client,  # noqa: F811
    team,  # noqa: F811
    db_session,
    person,
):
    org, contact, log, draft = person
    ws = team.workspace.id
    org_id, contact_id, log_id, draft_id = org.id, contact.id, log.id, draft.id
    # An existing suppression from an earlier opt-out must survive.
    await consent.add_suppression(
        db_session, ws, identifier_type="email", value=contact.email, reason="Unsubscribed."
    )
    await db_session.commit()

    resp = await client.post(
        f"/organizations/{org_id}/contacts/{contact_id}/erase",
        headers=team.headers[Role.OWNER],
        json={"reason": "Asked us to delete their data"},
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["messages"] == 1 and result["drafts"] == 1 and result["conversations"] == 1
    assert result["suppressions_added"] == 1  # the phone; the email was already suppressed

    db_session.expire_all()
    erased = await db_session.get(OrganizationContact, contact_id)
    assert erased.erased_at is not None
    assert (erased.name, erased.email, erased.phone, erased.role) == (None, None, None, None)
    log_row = await db_session.get(CommunicationLog, log_id)
    assert log_row.body == privacy.ERASED and log_row.address is None and log_row.subject is None
    assert (await db_session.get(MessageDraft, draft_id)).body == privacy.ERASED
    conversation = await db_session.scalar(
        select(ConversationSession).where(ConversationSession.contact_id == contact_id)
    )
    assert conversation.summary is None and conversation.memory == {}

    # Suppression entries stay: the email (earlier) and the phone (added by the erasure).
    active = (
        await db_session.scalars(
            select(SuppressionRecord).where(
                SuppressionRecord.workspace_id == ws, SuppressionRecord.removed_at.is_(None)
            )
        )
    ).all()
    assert {(r.identifier_type, r.value) for r in active} >= {
        ("email", "rao@sunrise.example.in"),
        ("phone", "+919876543210"),
    }

    # The erasure is audited once; a second request changes nothing and logs nothing.
    resp = await client.post(
        f"/organizations/{org_id}/contacts/{contact_id}/erase",
        headers=team.headers[Role.OWNER],
        json={"reason": "again"},
    )
    assert resp.json()["already_erased"] is True
    erasures = (
        await db_session.scalars(select(AuditLog).where(AuditLog.action == "contact.erase"))
    ).all()
    assert len(erasures) == 1
    # Editing an erased contact back is refused.
    resp = await client.patch(
        f"/organizations/{org_id}/contacts/{contact_id}",
        headers=team.headers[Role.OWNER],
        json={"email": "rao@sunrise.example.in"},
    )
    assert resp.status_code == 409


async def test_declined_organizations_are_purged_after_retention(db_session, team, person):  # noqa: F811
    org, contact, _, _ = person
    ws = team.workspace.id
    org_id, contact_id = org.id, contact.id
    lead = Lead(
        workspace_id=ws,
        organization_id=org_id,
        stage="rejected",
        stage_changed_at=datetime.now(UTC) - timedelta(days=200),
    )
    db_session.add(lead)
    await db_session.commit()

    assert await privacy.purge_declined(db_session, retention_days=365) == []
    report = await privacy.purge_declined(db_session, retention_days=180)
    await db_session.commit()
    assert report == [{"organization_id": str(org_id), "contacts": 1}]
    db_session.expire_all()
    assert (await db_session.get(OrganizationContact, contact_id)).erased_at is not None
    purges = (
        await db_session.scalars(select(AuditLog).where(AuditLog.action == "retention.purge"))
    ).all()
    assert len(purges) == 1 and purges[0].actor_user_id is None
    # Nothing left to purge the next night.
    assert await privacy.purge_declined(db_session, retention_days=180) == []


# --- Logs ---------------------------------------------------------------------------------------


def capture_logs():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactingFilter())
    root = logging.getLogger()
    root.addHandler(handler)
    return stream, handler


def test_redaction():
    assert redact("from rao@sunrise.example.in") == "from r***@sunrise.example.in"
    assert redact("call +919876543210 now") == "call [phone] now"
    assert redact("run 3f2b1c9e-1111-2222-3333-444455556666 at 2026-12-12 10:00") == (
        "run 3f2b1c9e-1111-2222-3333-444455556666 at 2026-12-12 10:00"
    )
    stream, handler = capture_logs()
    try:
        logging.getLogger("test").warning(
            "send to %s failed",
            "rao@sunrise.example.in",
            extra={"body": BODY, "to": "rao@sunrise.example.in", "nested": {"text": "hi"}},
        )
    finally:
        logging.getLogger().removeHandler(handler)
    line = json.loads(stream.getvalue().strip())
    assert line["message"] == "send to r***@sunrise.example.in failed"
    assert line["body"] == "[redacted]" and line["nested"] == {"text": "[redacted]"}
    assert line["to"] == "r***@sunrise.example.in"
    assert "9876543210" not in stream.getvalue()
