"""WhatsApp pieces without the database (10A-10D): webhook signatures and parsing, the Meta Cloud
API requests and error classes, stop keywords, template placeholders, the dev allow-list for
phone numbers, and click-to-chat links."""

import hashlib
import hmac
import json

import httpx
import pytest

from app.core.config import Settings, get_settings
from app.integrations.whatsapp.base import (
    TemplateDraft,
    TemplateMessage,
    WhatsAppError,
    WhatsAppMessage,
)
from app.integrations.whatsapp.meta_cloud import MetaCloud, parse_webhook, verify_signature
from app.services.dispatch import click_to_chat
from app.services.send_policy import recipient_allowed
from app.services.whatsapp_inbound import is_stop_request
from app.services.whatsapp_templates import check_template, one_line, placeholders, render


def settings(**overrides):
    values = get_settings().model_dump() | {
        "whatsapp_access_token": "token",
        "whatsapp_phone_number_id": "PN1",
        "whatsapp_business_account_id": "WABA1",
        "whatsapp_graph_url": "https://graph.test/v21.0",
    }
    return Settings(**(values | overrides))


@pytest.fixture
def meta():
    requests = []
    responses = []

    def handler(request):
        requests.append(request)
        status, body = responses.pop(0) if responses else (200, {"messages": [{"id": "wamid.1"}]})
        return httpx.Response(status, json=body)

    MetaCloud.transport = httpx.MockTransport(handler)
    yield requests, responses
    MetaCloud.transport = None


def test_signature_check():
    body = b'{"object":"whatsapp_business_account"}'
    good = "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest()
    assert verify_signature(body, good, "secret")
    assert not verify_signature(body + b" ", good, "secret")
    assert not verify_signature(body, good, "other")
    assert not verify_signature(body, None, "secret")
    assert not verify_signature(body, good.removeprefix("sha256="), "secret")
    assert not verify_signature(body, good, "")


def test_parse_webhook_messages_statuses_and_templates():
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "metadata": {"phone_number_id": "PN1"},
                            "contacts": [{"wa_id": "919876543210", "profile": {"name": "Rao"}}],
                            "messages": [
                                {
                                    "from": "919876543210",
                                    "id": "wamid.in1",
                                    "timestamp": "1797224400",
                                    "type": "text",
                                    "text": {"body": "Yes, call me"},
                                    "context": {"id": "wamid.out1"},
                                },
                                {
                                    "from": "919876543210",
                                    "id": "wamid.in2",
                                    "timestamp": "1797224401",
                                    "type": "image",
                                    "image": {"id": "MEDIA1", "caption": "our form", "sha256": "x"},
                                },
                                {
                                    "from": "919876543210",
                                    "id": "wamid.in3",
                                    "timestamp": "1797224402",
                                    "type": "button",
                                    "button": {"text": "Stop promotions", "payload": "STOP"},
                                },
                            ],
                            "statuses": [
                                {
                                    "id": "wamid.out1",
                                    "status": "failed",
                                    "timestamp": "1797224403",
                                    "recipient_id": "919876543210",
                                    "errors": [{"code": 131026, "title": "Message undeliverable"}],
                                }
                            ],
                        },
                    },
                    {
                        "field": "message_template_status_update",
                        "value": {
                            "event": "REJECTED",
                            "message_template_id": 77,
                            "message_template_name": "fee_followup",
                            "message_template_language": "en",
                            "reason": "INCORRECT_CATEGORY",
                        },
                    },
                ]
            }
        ],
    }
    batch = parse_webhook(payload)
    text, image, button = batch.messages
    assert (text.from_phone, text.to_id, text.text, text.context_id) == (
        "+919876543210",
        "PN1",
        "Yes, call me",
        "wamid.out1",
    )
    assert text.profile_name == "Rao" and text.occurred_at.year == 2026
    assert (image.kind, image.text) == ("image", "our form")  # the media id is not carried
    assert "MEDIA1" not in repr(image)
    assert (button.text, button.button_payload) == ("Stop promotions", "STOP")
    (status,) = batch.statuses
    assert (status.status, status.error) == ("failed", "131026 Message undeliverable")
    (template,) = batch.templates
    assert (template.name, template.status, template.reason, template.provider_template_id) == (
        "fee_followup",
        "rejected",
        "INCORRECT_CATEGORY",
        "77",
    )
    assert parse_webhook({"object": "page"}).messages == []


async def test_meta_sends_templates_and_text(meta):
    requests, _ = meta
    provider = MetaCloud(settings())
    result = await provider.send(
        WhatsAppMessage(
            to="+91 98765 43210", template=TemplateMessage("fee_followup", "en", ["Mr Rao", "Acme"])
        )
    )
    assert (result.provider, result.provider_message_id) == ("meta_cloud", "wamid.1")
    request = requests[0]
    assert str(request.url) == "https://graph.test/v21.0/PN1/messages"
    assert request.headers["Authorization"] == "Bearer token"
    body = json.loads(request.content)
    assert body["to"] == "919876543210" and body["type"] == "template"
    assert body["template"]["language"] == {"code": "en"}
    assert body["template"]["components"][0]["parameters"] == [
        {"type": "text", "text": "Mr Rao"},
        {"type": "text", "text": "Acme"},
    ]
    await provider.send(WhatsAppMessage(to="+919876543210", text="Hello", from_id="PN2"))
    assert str(requests[1].url).endswith("/PN2/messages")
    assert json.loads(requests[1].content)["text"] == {"body": "Hello", "preview_url": False}


@pytest.mark.parametrize(
    ("status", "code", "permanent"),
    [
        (400, 131047, True),
        (400, 100, True),
        (400, 130429, False),
        (500, None, False),
        (429, 4, False),
    ],
)
async def test_meta_error_classes(meta, status, code, permanent):
    _, responses = meta
    responses.append((status, {"error": {"code": code, "message": "nope"}}))
    with pytest.raises(WhatsAppError) as caught:
        await MetaCloud(settings()).send(WhatsAppMessage(to="+919876543210", text="Hi"))
    assert caught.value.permanent is permanent


async def test_meta_needs_credentials():
    with pytest.raises(WhatsAppError) as caught:
        await MetaCloud(settings(whatsapp_access_token=None)).send(
            WhatsAppMessage(to="+919876543210", text="Hi")
        )
    assert caught.value.permanent


async def test_meta_templates_list_pages_and_submit(meta):
    requests, responses = meta
    responses += [
        (
            200,
            {
                "data": [
                    {
                        "id": "1",
                        "name": "a",
                        "language": "en",
                        "status": "APPROVED",
                        "category": "MARKETING",
                        "components": [{"type": "BODY", "text": "Hi {{1}}"}],
                    }
                ],
                "paging": {"next": "https://graph.test/v21.0/WABA1/message_templates?after=x"},
            },
        ),
        (200, {"data": [{"id": "2", "name": "b", "language": "hi", "status": "PAUSED"}]}),
        (200, {"id": "3", "status": "PENDING", "category": "MARKETING"}),
    ]
    provider = MetaCloud(settings())
    found = await provider.list_templates()
    assert [(t.name, t.status, t.body) for t in found] == [
        ("a", "approved", "Hi {{1}}"),
        ("b", "paused", ""),
    ]
    assert "after=x" in str(requests[1].url)
    made = await provider.submit_template(
        TemplateDraft("fee_followup", "en", "marketing", "Hello {{1}}", ["Mr Rao"])
    )
    assert (made.status, made.provider_template_id) == ("pending", "3")
    sent = json.loads(requests[2].content)
    assert sent["category"] == "MARKETING"
    assert sent["components"] == [
        {"type": "BODY", "text": "Hello {{1}}", "example": {"body_text": [["Mr Rao"]]}}
    ]


@pytest.mark.parametrize(
    "text",
    [
        "STOP",
        "Stop!",
        "stop please 🙏",
        "Please stop messaging me",
        "unsubscribe",
        "Don't message me again",
        "बंद करो",
        "कृपया मैसेज मत भेजो",
        "band karo",
        "Bhai mat bhejo",
    ],
)
def test_stop_requests(text):
    assert is_stop_request(text)


@pytest.mark.parametrize(
    "text",
    [
        "Yes, please call me tomorrow",
        "Can you stop by our office on Monday to show the fee software to our accountant?",
        "The bus stop near our school is busy",
        "",
        "Interested",
    ],
)
def test_not_stop_requests(text):
    assert not is_stop_request(text)


def test_stop_button_payload():
    assert is_stop_request("", "STOP")
    assert is_stop_request("Stop promotions")
    assert not is_stop_request("Tell me more", "MORE_INFO")


def test_template_placeholders():
    assert placeholders("Hi {{1}}, {{ 2 }} and {{1}}") == [1, 2]
    assert render("Hi {{1}} from {{2}}", ["Mr Rao", "Acme"]) == "Hi Mr Rao from Acme"
    assert one_line("a\n\tb     c ") == "a b c"
    check_template("fee_followup", "Hi {{1}}", ["contact_name"], "marketing")
    for name, body, variables, category in [
        ("Fee Followup", "Hi", [], "marketing"),
        ("fee", "Hi {{2}}", ["contact_name"], "marketing"),
        ("fee", "Hi {{1}}", [], "marketing"),
        ("fee", "Hi {{1}}", ["nickname"], "marketing"),
        ("fee", "Hi", [], "promo"),
    ]:
        with pytest.raises(Exception) as caught:
            check_template(name, body, variables, category)
        assert getattr(caught.value, "status_code", None) == 422


def test_allow_list_for_phone_numbers():
    dev = settings(app_env="development", allowed_recipients="@example.in, +91 98765 43210")
    assert recipient_allowed("+919876543210", dev)
    assert not recipient_allowed("+919876543211", dev)
    assert recipient_allowed("office@a.example.in", dev)
    production = dev.model_copy(update={"app_env": "production"})
    assert recipient_allowed("+919876543211", production)


def test_click_to_chat_link():
    assert (
        click_to_chat("+91 98765 43210", "Hello Mr Rao & team")
        == "https://wa.me/919876543210?text=Hello%20Mr%20Rao%20%26%20team"
    )
