"""8G, 9A, 10C: ``services/dispatch.py`` is the only path from the app to a channel sender, an
email provider or a WhatsApp sender.

A code search over ``app/``: no module outside the provider packages and dispatch may import the
sender or provider registries or call them, and no module outside the provider packages may import
a provider library. A message can then only leave through dispatch, which runs the send policy.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
PROVIDER_PACKAGES = (
    APP / "integrations" / "channels",
    APP / "integrations" / "email",
    APP / "integrations" / "whatsapp",
    APP / "integrations" / "voice",
    APP / "integrations" / "sms",
    APP / "integrations" / "social",
)
CHANNEL_MODULES = (
    "app.integrations.channels",
    "app.integrations.email",
    "app.integrations.whatsapp",
    "app.integrations.voice",
    "app.integrations.sms",
    "app.integrations.social",
)
DISPATCH = APP / "services" / "dispatch.py"

# Names that hand out or are senders.
SENDER_NAMES = {
    "get_sender",
    "ChannelSender",
    "SenderFactory",
    "_SENDERS",
    "get_email_provider",
    "EmailProvider",
    "EmailProviderFactory",
    "_EMAIL_PROVIDERS",
    "get_whatsapp_sender",
    "WhatsAppSender",
    "WhatsAppSenderFactory",
    "_WHATSAPP_SENDERS",
    "get_voice_provider",
    "VoiceProviderFactory",
    "_VOICE_PROVIDERS",
    "get_sms_sender",
    "SmsSender",
    "SmsSenderFactory",
    "_SMS_SENDERS",
    "get_social_sender",
    "SocialSender",
    "SocialSenderFactory",
    "_SOCIAL_SENDERS",
}
# Libraries that talk to a messaging provider. Add new ones here when a channel adapter lands.
PROVIDER_MODULES = {
    "smtplib",
    "aiosmtplib",
    "email.mime",
    "twilio",
    "sendgrid",
    "postmarker",
    "boto3",
    "mailjet_rest",
    "resend",
    "vonage",
    "plivo",
}


def _python_files() -> list[Path]:
    return sorted(
        p for p in APP.rglob("*.py") if not any(pkg in p.parents for pkg in PROVIDER_PACKAGES)
    )


def _violations(path: Path, source: str) -> list[str]:
    found: list[str] = []
    tree = ast.parse(source, filename=str(path))
    allowed_sender = path == DISPATCH
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if any(module == m or module.startswith(m + ".") for m in PROVIDER_MODULES):
                found.append(f"{path}:{node.lineno} imports provider library {module}")
            if module.startswith(CHANNEL_MODULES[0]) and not allowed_sender:
                found.append(f"{path}:{node.lineno} imports {module}")
            if not allowed_sender and any(a.name in SENDER_NAMES for a in node.names):
                found.append(f"{path}:{node.lineno} imports a sender name from {module}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if any(alias.name == m or alias.name.startswith(m + ".") for m in PROVIDER_MODULES):
                    found.append(f"{path}:{node.lineno} imports provider library {alias.name}")
                if alias.name.startswith(CHANNEL_MODULES) and not allowed_sender:
                    found.append(f"{path}:{node.lineno} imports {alias.name}")
        elif isinstance(node, ast.Name) and node.id in SENDER_NAMES and not allowed_sender:
            found.append(f"{path}:{node.lineno} uses {node.id}")
    return found


def test_only_dispatch_reaches_a_sender() -> None:
    problems: list[str] = []
    for path in _python_files():
        problems += _violations(path, path.read_text(encoding="utf-8"))
    assert not problems, "Send only through app/services/dispatch.py:\n" + "\n".join(problems)


def test_dispatch_is_the_path() -> None:
    source = DISPATCH.read_text(encoding="utf-8")
    assert "get_sender" in source and "evaluate_send" in source


def test_the_search_catches_a_direct_call() -> None:
    elsewhere = APP / "services" / "campaigns.py"
    for source in (
        "from app.integrations.channels.base import get_sender\n",
        "import app.integrations.channels.fake\n",
        "import smtplib\n",
        "from twilio.rest import Client\n",
        "sender = get_sender('smtp')\n",
        "from app.integrations.email import get_email_provider\n",
        "import app.integrations.email.ses\n",
        "import boto3\n",
        "from app.integrations.whatsapp.base import get_whatsapp_sender\n",
        "import app.integrations.whatsapp.meta_cloud\n",
        "sender = get_whatsapp_sender('meta_cloud', settings)\n",
    ):
        assert _violations(elsewhere, source), source
    assert not _violations(DISPATCH, "from app.integrations.channels.base import get_sender\n")
