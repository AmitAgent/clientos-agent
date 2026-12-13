"""Email channel units (9A-9G) that need no database: the SES adapter and rate limiter, SES
notification parsing, address validation, unsubscribe tokens, rendering helpers, reply parsing
and the DNS checker."""

import uuid

import pytest
from botocore.exceptions import ClientError

from app.core.config import Settings
from app.integrations.email.base import EmailMessage, EmailSendError
from app.integrations.email.ses import RateLimiter, SesProvider, parse_ses_notification
from app.services import dns_check, email_validation, unsubscribe
from app.services.email_render import plus_address
from app.services.inbound_email import parse, strip_quoted
from app.services.send_policy import recipient_allowed


def settings(**values) -> Settings:
    base = {
        "app_env": "test",
        "database_url": "postgresql+asyncpg://u:p@localhost:5432/test",
        "redis_url": "redis://localhost:6379/0",
    }
    return Settings(_env_file=None, **{**base, **values})  # type: ignore[call-arg]


MESSAGE = EmailMessage(
    to="office@sunrise.example.in",
    from_address="asha@acme.example",
    from_name="Asha Verma",
    subject="Fee receipts",
    text="Hello",
    html="<p>Hello</p>",
    reply_to="asha+abc@acme.example",
    headers={"Message-ID": "<1@acme.example>"},
)


# --- 9A: allow-list ------------------------------------------------------------------------------


def test_allow_list_matches_addresses_and_domains_outside_production():
    s = settings(allowed_recipients="me@gmail.com, @example.in")
    assert recipient_allowed("Me@Gmail.com", s)
    assert recipient_allowed("office@sunrise.example.in", s)  # subdomain of an allowed domain
    assert not recipient_allowed("office@notexample.in", s)
    assert not recipient_allowed("someone@gmail.com", s)
    assert not recipient_allowed("x@y.z", settings())  # empty list: nobody
    assert recipient_allowed(
        "anyone@anywhere.com",
        settings(app_env="production", jwt_secret="x", field_encryption_keys="k"),
    )


def test_mime_has_text_html_and_headers():
    mime = MESSAGE.to_mime()
    assert mime["Message-ID"] == "<1@acme.example>" and mime["Reply-To"] == "asha+abc@acme.example"
    assert [p.get_content_type() for p in mime.iter_parts()] == ["text/plain", "text/html"]
    assert plus_address("asha+old@acme.example", "abc") == "asha+abc@acme.example"


# --- 9B: SES ----------------------------------------------------------------------------------


class StubSes:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def send_email(self, **request):
        self.calls.append(request)
        if self.error:
            raise ClientError({"Error": {"Code": self.error, "Message": "no"}}, "SendEmail")
        return {"MessageId": "0100018c-ses-id"}


async def test_ses_sends_the_raw_message_and_returns_its_id():
    stub = StubSes()
    provider = SesProvider(settings(ses_configuration_set="outreach", ses_max_send_rate=500), stub)
    result = await provider.send(MESSAGE)
    assert (result.provider, result.provider_message_id) == ("ses", "0100018c-ses-id")
    (request,) = stub.calls
    assert request["FromEmailAddress"] == "asha@acme.example"
    assert request["Destination"] == {"ToAddresses": ["office@sunrise.example.in"]}
    assert request["ConfigurationSetName"] == "outreach"
    assert b"Subject: Fee receipts" in request["Content"]["Raw"]["Data"]


@pytest.mark.parametrize(("code", "permanent"), [("MessageRejected", True), ("Throttling", False)])
async def test_ses_errors_say_whether_to_retry(code, permanent):
    provider = SesProvider(settings(ses_max_send_rate=500), StubSes(code))
    with pytest.raises(EmailSendError) as caught:
        await provider.send(MESSAGE)
    assert caught.value.permanent is permanent


async def test_rate_limiter_spaces_sends():
    now = [0.0]
    waits = []

    async def sleep(seconds):
        waits.append(round(seconds, 3))
        now[0] += seconds

    limiter = RateLimiter(2.0, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        await limiter.acquire()
    assert waits == [0.5, 0.5]


def test_ses_notifications_become_events():
    mail = {"messageId": "ses-1"}
    hard = parse_ses_notification(
        {
            "notificationType": "Bounce",
            "mail": mail,
            "bounce": {
                "bounceType": "Permanent",
                "bounceSubType": "General",
                "timestamp": "2026-12-14T06:00:00.000Z",
                "bouncedRecipients": [
                    {"emailAddress": "Office@Sunrise.example.in", "diagnosticCode": "550 5.1.1"}
                ],
            },
        },
        "sns-1",
    )
    assert [(e.kind, e.address, e.detail) for e in hard] == [
        ("hard_bounce", "office@sunrise.example.in", "550 5.1.1")
    ]
    soft = parse_ses_notification(
        {
            "eventType": "Bounce",
            "mail": mail,
            "bounce": {"bounceType": "Transient", "bouncedRecipients": [{"emailAddress": "a@b.c"}]},
        },
        "sns-2",
    )
    assert soft[0].kind == "soft_bounce"
    complaint = parse_ses_notification(
        {
            "notificationType": "Complaint",
            "mail": mail,
            "complaint": {"complainedRecipients": [{"emailAddress": "a@b.c"}]},
        },
        "sns-3",
    )
    assert complaint[0].kind == "complaint"
    delivered = parse_ses_notification(
        {"notificationType": "Delivery", "mail": mail, "delivery": {"recipients": ["a@b.c"]}},
        "sns-4",
    )
    assert delivered[0].kind == "delivered"
    assert parse_ses_notification({"notificationType": "Received", "mail": mail}, "x") == []


# --- 9C: address validation ---------------------------------------------------------------------


async def test_malformed_address_and_domain_without_mx_fail_and_valid_passes():
    s = settings()
    bad = await email_validation.check_address("not an email", s)
    assert bad.validity == "invalid"
    no_mx = await email_validation.check_address("office@school.nomx.example", s)
    assert no_mx.validity == "invalid" and "no MX" in (no_mx.reason or "")
    throwaway = await email_validation.check_address("x@mailinator.com", s)
    assert throwaway.validity == "invalid" and "Disposable" in (throwaway.reason or "")
    good = await email_validation.check_address("office@sunrise.example.in", s)
    assert (good.validity, good.role_account) == ("valid", True)
    person = await email_validation.check_address("r.rao@sunrise.example.in", s)
    assert (person.validity, person.role_account) == ("valid", False)


async def test_mx_answers_are_cached_and_timeouts_are_unknown():
    calls = []

    async def lookup(domain, timeout):
        calls.append(domain)
        if domain == "slow.example":
            raise email_validation.DnsTimeout("timeout")
        return ["mx.example"]

    email_validation.set_mx_lookup(lookup)
    s = settings()
    await email_validation.check_address("a@cached.example", s)
    await email_validation.check_address("b@cached.example", s)
    assert calls == ["cached.example"]
    slow = await email_validation.check_address("a@slow.example", s)
    assert slow.validity == "unknown"


# --- 9D: tokens ----------------------------------------------------------------------------------


def test_unsubscribe_token_round_trips_and_rejects_tampering():
    s = settings()
    data = unsubscribe.UnsubscribeToken(
        workspace_id=uuid.uuid4(), organization_id=uuid.uuid4(), address="Office@X.example"
    )
    token = unsubscribe.make_token(data, s)
    read = unsubscribe.read_token(token, s)
    assert read.organization_id == data.organization_id and read.address == "office@x.example"
    body, signature = token.split(".")
    for bad in (f"{body}x.{signature}", f"{body}.{signature[:-2]}AA", "garbage", ""):
        with pytest.raises(Exception, match="not valid"):
            unsubscribe.read_token(bad, s)
    with pytest.raises(Exception, match="not valid"):
        unsubscribe.read_token(token, settings(jwt_secret="another-secret"))


# --- 9G: reply parsing ---------------------------------------------------------------------------


def test_quoted_history_is_removed():
    gmail = "Yes, please call me.\n\nOn Mon, 14 Dec 2026 at 11:30, Asha <a@b.c> wrote:\n> Hello"
    assert strip_quoted(gmail) == "Yes, please call me."
    wrapped = "Sure.\n\nOn Mon, 14 Dec 2026 at 11:30, Asha Verma\n<asha@acme.example> wrote:\n> Hi"
    assert strip_quoted(wrapped) == "Sure."
    outlook = "Interested.\n\nFrom: Asha Verma <a@b.c>\nSent: Monday\nTo: Rao\nSubject: Fees"
    assert strip_quoted(outlook) == "Interested."
    original = "Ok\n-----Original Message-----\nFrom: x"
    assert strip_quoted(original) == "Ok"
    hindi = "हाँ, बात करते हैं।\n\nसोम, 14 दिस॰ 2026 को आशा <a@b.c> ने लिखा:\n> नमस्ते"
    assert strip_quoted(hindi) == "हाँ, बात करते हैं।"
    keeps = "From: our accounts team, the fees are collected monthly."
    assert strip_quoted(keeps) == keeps


def test_parse_reads_headers_and_flags_auto_replies():
    raw = (
        b"From: Mr Rao <Office@Sunrise.example.in>\r\nTo: asha+abc@acme.example\r\n"
        b"Subject: Automatic reply: Fee receipts\r\nMessage-ID: <r1@sunrise.example.in>\r\n"
        b"In-Reply-To: <1@acme.example>\r\nReferences: <0@acme.example> <1@acme.example>\r\n"
        b"Auto-Submitted: auto-replied\r\n\r\nI am away."
    )
    parsed = parse(raw)
    assert parsed.from_address == "office@sunrise.example.in"
    assert parsed.recipients == ["asha+abc@acme.example"]
    assert parsed.in_reply_to == "<1@acme.example>"
    assert parsed.references == ["<0@acme.example>", "<1@acme.example>"]
    assert parsed.auto_reply and parsed.auto_reason == "Auto-Submitted: auto-replied"
    human = parse(
        raw.replace(b"Auto-Submitted: auto-replied\r\n", b"").replace(b"Automatic", b"Re")
    )
    assert not human.auto_reply
    ooo = parse(
        raw.replace(b"Auto-Submitted: auto-replied\r\n", b"").replace(
            b"Automatic reply", b"Out of Office"
        )
    )
    assert ooo.auto_reply


# --- 9F: DNS checker -----------------------------------------------------------------------------


def fake_dns(records):
    async def lookup(name, rdtype, timeout):
        value = records.get((name, rdtype), [])
        if value == "timeout":
            raise dns_check.DnsTimeout("t")
        return value

    return lookup


async def test_dns_checker_reports_present_and_missing_records():
    s = settings(ses_dkim_tokens="tok1,tok2")
    dns_check.set_lookup(
        fake_dns(
            {
                ("mail.acme.example", "TXT"): ["v=spf1 include:amazonses.com ~all"],
                ("tok1._domainkey.acme.example", "CNAME"): ["tok1.dkim.amazonses.com"],
                ("tok2._domainkey.acme.example", "CNAME"): ["tok2.dkim.amazonses.com"],
                ("_dmarc.acme.example", "TXT"): ["v=DMARC1; p=none; rua=mailto:d@acme.example"],
                ("mail.acme.example", "MX"): ["feedback-smtp.ap-south-1.amazonses.com"],
            }
        )
    )
    try:
        good = await dns_check.check_domain("Acme.example", s, mail_from="mail.acme.example")
        assert good.ok, good.records
        assert [r.record for r in good.records] == ["spf", "dkim", "dkim", "dmarc", "mail_from_mx"]
        assert "p=none" in (good.records[3].detail or "")

        dns_check.set_lookup(
            fake_dns(
                {
                    ("other.example", "TXT"): [
                        "v=spf1 include:_spf.google.com ~all",
                        "v=spf1 -all",
                    ],
                    ("tok1._domainkey.other.example", "CNAME"): ["wrong.example"],
                    ("tok2._domainkey.other.example", "CNAME"): "timeout",
                }
            )
        )
        bad = await dns_check.check_domain("other.example", s)
        assert not bad.ok
        assert [(r.record, r.status) for r in bad.records] == [
            ("spf", "invalid"),
            ("dkim", "invalid"),
            ("dkim", "unknown"),
            ("dmarc", "missing"),
        ]
        no_tokens = await dns_check.check_domain("other.example", settings())
        assert no_tokens.records[1].status == "unknown"
    finally:
        dns_check.set_lookup(None)
