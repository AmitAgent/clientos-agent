"""Logs carry no message bodies or full contact addresses (15C), checked over the whole MVP
flow at DEBUG level."""

import logging

from tests.e2e import test_mvp_flow as mvp
from tests.e2e.test_mvp_flow import (  # noqa: F401  fixtures and the flow
    api_app,
    client,
    fakes,
    jobs,
    knowledge,
    saver,
    sessions,
    tenant,
    world,
)
from tests.security.test_privacy import capture_logs


async def test_full_flow_logs_no_raw_email_bodies(
    client,  # noqa: F811
    tenant,  # noqa: F811
    db_session,
    world,  # noqa: F811
    knowledge,  # noqa: F811
    jobs,  # noqa: F811
):
    """The MVP flow (send, reply, classification, escalation) at DEBUG leaves no message body
    and no full contact address in the logs."""
    stream, handler = capture_logs()
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.DEBUG)
    try:
        await mvp.test_mvp_flow_from_new_organization_to_owner_notification(
            client, tenant, db_session, world, knowledge, jobs
        )
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    output = stream.getvalue()
    assert output, "nothing was logged"
    assert "Please tell me more about the fee tool" not in output
    assert "office@sunrise.example.in" not in output
