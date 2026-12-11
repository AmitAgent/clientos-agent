"""Delivery events, authentication status and deliverability (9E, 9F, 9H): the signed SES webhook,
bounce and complaint rules applied once, the DNS status endpoint, and the health gate that pauses
campaigns and holds a new domain to its warm-up cap."""

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import func, select

from app.api.webhooks import email as webhook
from app.core.config import get_settings
from app.integrations.email import sns
from app.integrations.email.fake import FakeEmailProvider
from app.models.campaign import Campaign
from app.models.communication import CommunicationLog
from app.models.email import EmailEvent
from app.models.message_draft import MessageDraft
from app.models.suppression_record import SuppressionRecord
from app.services import consent, dns_check
from app.services.send_policy import evaluate_send
from tests.db.test_email_channel import reply_to, sent_email
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers (pytest finds fixtures here)
    DAYTIME,
    api_app,
    channel,
    client,
    drafted_campaign,
    fakes,
    jobs,
    org_with_contact,
    ready,
    sessions,
    tenant,
)

TOPIC = "arn:aws:sns:ap-south-1:123456789012:ses-events"
CERT_URL = "https://sns.ap-south-1.amazonaws.com/SimpleNotificationService-test.pem"
WHEN = DAYTIME.isoformat().replace("+00:00", "Z")


@pytest.fixture(scope="module")
def signing_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "sns.amazonaws.com")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(datetime(2026, 1, 1, tzinfo=UTC))
        .not_valid_after(datetime(2028, 1, 1, tzinfo=UTC))
        .sign(key, hashes.SHA256())
    )
    return key, cert.public_bytes(serialization.Encoding.PEM)


@pytest.fixture(autouse=True)
def aws(signing_key, monkeypatch):
    _, pem = signing_key

    async def fetch(url):
        assert url == CERT_URL
        return pem

    sns.set_certificate_fetcher(fetch)
    monkeypatch.setattr(get_settings(), "ses_sns_topic_arns", TOPIC)
    yield
    sns.set_certificate_fetcher(None)


@pytest.fixture
def signed(signing_key):
    key, _ = signing_key

    def make(body, *, kind="Notification", topic=TOPIC, message_id=None, **extra):
        message = {
            "Type": kind,
            "MessageId": message_id or str(uuid.uuid4()),
            "TopicArn": topic,
            "Message": body if isinstance(body, str) else json.dumps(body),
            "Timestamp": WHEN,
            "SignatureVersion": "2",
            "SigningCertURL": CERT_URL,
            **extra,
        }
        signature = key.sign(sns.string_to_sign(message), padding.PKCS1v15(), hashes.SHA256())
        message["Signature"] = base64.b64encode(signature).decode()
        return message

    return make


def bounce(message_id, kind="Permanent", address="office@sunrise.example.in"):
    return {
        "notificationType": "Bounce",
        "mail": {"messageId": message_id},
        "bounce": {
            "bounceType": kind,
            "bounceSubType": "General",
            "timestamp": WHEN,
            "bouncedRecipients": [{"emailAddress": address, "diagnosticCode": "550 5.1.1 unknown"}],
        },
    }


async def post(client, message):
    return await client.post("/webhooks/email/ses", content=json.dumps(message))


# --- 9E ------------------------------------------------------------------------------------------


async def test_hard_bounce_is_applied_once_and_blocks_further_sends(
    client, tenant, db_session, sessions, jobs, signed
):
    world, log = await sent_email(client, tenant, db_session, sessions, jobs)
    message = signed(bounce(log.provider_message_id))
    first = await post(client, message)
    assert first.status_code == 200 and first.json()["events"] == ["applied"], first.text
    replay = await post(client, message)  # SNS delivers it again
    assert replay.json()["events"] == ["duplicate"]
    assert await db_session.scalar(select(func.count()).select_from(EmailEvent)) == 1

    await db_session.refresh(log)
    await db_session.refresh(world.contact)
    assert log.status == "bounced" and "550" in log.error
    assert world.contact.email_validity == "invalid"
    record = await db_session.scalar(select(SuppressionRecord))
    assert (record.source, record.channel, record.value) == (
        "bounce",
        "email",
        "office@sunrise.example.in",
    )
    decision = await consent.can_contact(db_session, world.org, world.contact, "email")
    assert not decision.allowed


async def test_soft_bounces_suppress_after_the_limit(
    client, tenant, db_session, sessions, jobs, signed, monkeypatch
):
    monkeypatch.setattr(get_settings(), "email_soft_bounce_limit", 3)
    world, log = await sent_email(client, tenant, db_session, sessions, jobs)
    for n in range(3):
        resp = await post(client, signed(bounce(log.provider_message_id, kind="Transient")))
        assert resp.json()["events"] == ["applied"]
        allowed = (await consent.can_contact(db_session, world.org, world.contact, "email")).allowed
        assert allowed is (n < 2)
    await db_session.refresh(log)
    assert log.status == "sent" and log.data["soft_bounces"] == 3


async def test_complaint_suppresses_every_channel_and_flags_the_campaign(
    client, tenant, db_session, sessions, jobs, signed
):
    world, log = await sent_email(client, tenant, db_session, sessions, jobs)
    complaint = {
        "notificationType": "Complaint",
        "mail": {"messageId": log.provider_message_id},
        "complaint": {
            "timestamp": WHEN,
            "complaintFeedbackType": "abuse",
            "complainedRecipients": [{"emailAddress": "office@sunrise.example.in"}],
        },
    }
    assert (await post(client, signed(complaint))).json()["events"] == ["applied"]
    await db_session.refresh(log)
    campaign = await db_session.get(Campaign, uuid.UUID(world.campaign["id"]))
    await db_session.refresh(campaign)
    assert log.status == "complained" and campaign.complaint_count == 1
    record = await db_session.scalar(select(SuppressionRecord))
    assert (record.source, record.channel) == ("complaint", "any")
    read = (await client.get(f"/campaigns/{campaign.id}", headers=tenant.a)).json()
    assert read["complaint_count"] == 1


async def test_delivery_marks_delivered_but_never_undoes_a_bounce(
    client, tenant, db_session, sessions, jobs, signed
):
    _, log = await sent_email(client, tenant, db_session, sessions, jobs)
    delivery = {
        "notificationType": "Delivery",
        "mail": {"messageId": log.provider_message_id},
        "delivery": {"timestamp": WHEN, "recipients": ["office@sunrise.example.in"]},
    }
    await post(client, signed(delivery))
    await db_session.refresh(log)
    assert log.status == "delivered" and log.delivered_at is not None
    await post(client, signed(bounce(log.provider_message_id)))
    await post(client, signed(delivery))
    await db_session.refresh(log)
    assert log.status == "bounced"
    unknown = await post(client, signed(bounce("not-ours")))
    assert unknown.json()["events"] == ["unknown_message"]


async def test_signature_failures_are_rejected(client, tenant, db_session, sessions, jobs, signed):
    _, log = await sent_email(client, tenant, db_session, sessions, jobs)
    good = signed(bounce(log.provider_message_id))
    forged = {**good, "Message": json.dumps(bounce(log.provider_message_id, address="x@y.z"))}
    assert (await post(client, forged)).status_code == 403
    assert (
        await post(client, signed(bounce("x"), topic="arn:aws:sns:x:1:other"))
    ).status_code == 403
    not_aws = {**good, "SigningCertURL": "https://evil.example/cert.pem"}
    assert (await post(client, not_aws)).status_code == 403
    assert (await post(client, {**good, "SignatureVersion": "9"})).status_code == 403
    assert (await client.post("/webhooks/email/ses", content=b"not json")).status_code == 400
    await db_session.refresh(log)
    assert log.status == "sent"
    assert await db_session.scalar(select(func.count()).select_from(EmailEvent)) == 0


async def test_subscription_is_confirmed_only_for_aws_urls(client, signed, monkeypatch):
    visited = []

    async def confirm(url):
        visited.append(url)

    monkeypatch.setattr(webhook, "confirm_subscription", confirm)
    url = "https://sns.ap-south-1.amazonaws.com/?Action=ConfirmSubscription&Token=t"
    ok = await post(
        client, signed("confirm", kind="SubscriptionConfirmation", SubscribeURL=url, Token="t")
    )
    assert ok.json() == {"result": "subscribed"} and visited == [url]
    bad = signed(
        "confirm", kind="SubscriptionConfirmation", SubscribeURL="https://evil.example/", Token="t"
    )
    assert (await post(client, bad)).status_code == 400 and visited == [url]


async def test_ses_inbound_mail_is_ingested(client, tenant, db_session, sessions, jobs, signed):
    _, sent = await sent_email(client, tenant, db_session, sessions, jobs)
    (message,) = FakeEmailProvider.sent
    raw = reply_to(message, headers={"In-Reply-To": message.headers["Message-ID"]})
    received = {
        "notificationType": "Received",
        "mail": {"messageId": "inbound-1"},
        "receipt": {"action": {"type": "SNS", "encoding": "BASE64"}},
        "content": base64.b64encode(raw).decode(),
    }
    resp = await post(client, signed(received))
    assert resp.json() == {"result": "recorded"}
    reply = await db_session.scalar(
        select(CommunicationLog).where(CommunicationLog.direction == "inbound")
    )
    assert reply.session_id == sent.session_id and reply.provider == "ses"


# --- 9F ------------------------------------------------------------------------------------------


async def test_email_auth_status_for_the_sending_domain(client, tenant, db_session):
    assert (await client.get("/settings/email-auth", headers=tenant.a)).status_code == 404
    await channel(db_session, tenant.ws_a)

    async def lookup(name, rdtype, timeout):
        return {("acme.example", "TXT"): ["v=spf1 include:amazonses.com ~all"]}.get(
            (name, rdtype), []
        )

    dns_check.set_lookup(lookup)
    try:
        report = (await client.get("/settings/email-auth", headers=tenant.a)).json()
    finally:
        dns_check.set_lookup(None)
    assert report["domain"] == "acme.example" and report["ok"] is False
    statuses = {r["record"]: r["status"] for r in report["records"]}
    assert statuses == {"spf": "ok", "dkim": "unknown", "dmarc": "missing"}


# --- 9H ------------------------------------------------------------------------------------------


async def seed_sends(db_session, org, *, count, bounced=0, at, sender="asha@acme.example"):
    for n in range(count):
        db_session.add(
            CommunicationLog(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                channel="email",
                direction="outbound",
                status="bounced" if n < bounced else "delivered",
                sender_address=sender,
                address=f"p{n}@example.in",
                occurred_at=at,
                sent_at=at,
            )
        )
    await db_session.commit()


async def test_a_six_percent_bounce_rate_pauses_sending(
    client, tenant, db_session, sessions, jobs, signed
):
    world, log = await sent_email(client, tenant, db_session, sessions, jobs)
    # 99 earlier sends from the domain, 5 bounced; one more bounce makes 6 of 100.
    await seed_sends(db_session, world.org, count=99, bounced=5, at=DAYTIME - timedelta(days=3))
    await post(client, signed(bounce(log.provider_message_id)))

    campaign = (await client.get(f"/campaigns/{world.campaign['id']}", headers=tenant.a)).json()
    assert campaign["status"] == "paused"
    assert "Bounce rate 6.0%" in campaign["pause_reason"]

    draft_row = await db_session.get(MessageDraft, log.draft_id)
    result = await evaluate_send(db_session, draft_row, get_settings(), now=DAYTIME)
    health = next(r for r in result.rules if r.rule == "sender_health")
    assert not health.ok and "Bounce rate" in health.message

    resumed = await client.post(
        f"/campaigns/{world.campaign['id']}/status", json={"action": "resume"}, headers=tenant.a
    )
    assert resumed.json()["pause_reason"] is None


async def other_org(db_session, ready):
    org, _ = await org_with_contact(db_session, ready.org.workspace_id, name="Blue Bell School")
    return org


async def test_warm_up_cap_limits_day_one_volume(db_session, ready, monkeypatch):
    monkeypatch.setattr(get_settings(), "email_warmup_caps", "20,40")
    others = await other_org(db_session, ready)
    await seed_sends(db_session, others, count=19, at=DAYTIME - timedelta(hours=1))
    first = await evaluate_send(db_session, ready.draft, get_settings(), now=DAYTIME)
    assert [r.rule for r in first.rules if not r.ok] == []
    await seed_sends(db_session, others, count=1, at=DAYTIME - timedelta(minutes=5))
    capped = await evaluate_send(db_session, ready.draft, get_settings(), now=DAYTIME)
    (rule,) = [r for r in capped.rules if not r.ok]
    assert rule.rule == "sender_health" and "day 1" in rule.message and "allows 20" in rule.message
    # Day two allows 40: the same 20 sends yesterday leave room today.
    tomorrow = await evaluate_send(
        db_session, ready.draft, get_settings(), now=DAYTIME + timedelta(days=1)
    )
    assert [r.rule for r in tomorrow.rules if not r.ok] == []


async def test_small_samples_do_not_pause(db_session, ready):
    others = await other_org(db_session, ready)
    await seed_sends(db_session, others, count=10, bounced=5, at=DAYTIME - timedelta(days=2))
    result = await evaluate_send(db_session, ready.draft, get_settings(), now=DAYTIME)
    assert [r.rule for r in result.rules if not r.ok] == []


async def test_deliverability_report(client, tenant, db_session):
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    await channel(db_session, tenant.ws_a)
    now = datetime.now(UTC)
    await seed_sends(db_session, org, count=4, bounced=1, at=now - timedelta(days=1))
    report = (await client.get("/deliverability", headers=tenant.a)).json()
    (domain,) = report["domains"]
    assert (domain["domain"], domain["sent"], domain["bounced"]) == ("acme.example", 4, 1)
    assert sum(d["sent"] for d in domain["days"]) == 4 and domain["days"][0]["bounced"] == 1
    assert report["thresholds"]["bounce_rate_max"] == get_settings().deliverability_bounce_rate_max
    assert (await client.get("/deliverability", headers=tenant.b)).json()["domains"] == []
