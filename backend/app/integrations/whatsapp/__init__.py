"""WhatsApp providers (10A, 10B). See base.py for the contract. Importing this package registers
the Meta Cloud API adapter; the fake one is registered by tests."""

from app.integrations.whatsapp import meta_cloud  # noqa: F401  registers the provider
