"""Analytics (19A-19E): numbers match seeded data, the cost ledger matches tracked executions,
a corrected label changes accuracy, CSV export matches the page, and a failure shows up in the
monitoring view."""

import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.core.config import get_settings
from app.models.agent_execution import AgentExecution
from app.models.campaign import Campaign, CampaignTarget
from app.models.communication import CommunicationLog
from app.models.conversation import MessageClassification
from app.models.cost_entry import CostEntry
from app.models.job import Job
from app.models.project import Project
from app.services import clients, communications, costs, leads
from tests.db.test_outreach import (  # noqa: F401  fixtures and helpers
    DAYTIME,
    api_app,
    client,
    fakes,
    jobs,
    org_with_contact,
    sessions,
    tenant,
)

DAY = date(2026, 12, 10)
AT = datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
RANGE = {"start": "2026-12-01", "end": "2026-12-12"}


async def message(db_session, org, person, direction, *, at, channel="email", **extra):
    log = await communications.record_message(
        db_session,
        org,
        channel=channel,
        direction=direction,
        body=extra.pop("body", "Hello"),
        contact=person,
        address=person.email if channel == "email" else person.phone,
        provider=extra.pop("provider", "fake"),
        provider_message_id=f"m-{uuid.uuid4().hex}",
        occurred_at=at,
        status=extra.pop("status", "sent" if direction == "outbound" else "received"),
        **extra,
    )
    if direction == "outbound":
        log.sent_at = at
    return log


async def classify(db_session, log, label, corrected=None):
    row = MessageClassification(
        workspace_id=log.workspace_id,
        organization_id=log.organization_id,
        session_id=log.session_id,
        communication_log_id=log.id,
        label=label,
        raw_label=label,
        confidence=0.9,
        created_at=AT + timedelta(days=1),
        source="model",
        corrected_label=corrected,
    )
    db_session.add(row)
    return row


async def seeded(db_session, tenant):
    """Four schools contacted by one campaign: two replied, one interested (and converted)."""
    campaign = Campaign(workspace_id=tenant.ws_a, name="Patna schools", channel="email")
    db_session.add(campaign)
    await db_session.flush()
    orgs = []
    for i, name in enumerate(["Alpha School", "Beta School", "Gamma School", "Delta School"]):
        org, person = await org_with_contact(db_session, tenant.ws_a, name=name)
        db_session.add(
            CampaignTarget(
                workspace_id=tenant.ws_a,
                campaign_id=campaign.id,
                organization_id=org.id,
                created_at=AT - timedelta(days=1),
            )
        )
        await message(
            db_session, org, person, "outbound", at=AT + timedelta(hours=i), campaign_id=campaign.id
        )
        orgs.append((org, person))
    # A bounced message to a fifth school does not count as contacted.
    fifth, fifth_person = await org_with_contact(db_session, tenant.ws_a, name="Epsilon School")
    await message(db_session, fifth, fifth_person, "outbound", at=AT, status="bounced")

    (alpha, alpha_p), (beta, beta_p) = orgs[0], orgs[1]
    reply_a = await message(db_session, alpha, alpha_p, "inbound", at=AT + timedelta(days=1))
    reply_b = await message(db_session, beta, beta_p, "inbound", at=AT + timedelta(days=1))
    auto = await message(
        db_session,
        orgs[2][0],
        orgs[2][1],
        "inbound",
        at=AT + timedelta(days=1),
        data={"auto_reply": True},
    )
    await db_session.flush()
    await classify(db_session, reply_a, "interested")
    await classify(db_session, reply_b, "question", corrected="not_interested")
    await classify(db_session, auto, "auto_reply")
    lead = await leads.ensure_lead(db_session, alpha)
    await leads.move_stage(db_session, lead, "contacted")
    await leads.move_stage(db_session, lead, "interested")
    client_row = await clients.convert(db_session, lead, user_id=None)
    client_row.converted_at = AT + timedelta(days=1)
    await db_session.commit()
    return campaign, orgs


async def test_funnel_rates_and_breakdowns_match_seeded_data(client, tenant, db_session):
    campaign, _ = await seeded(db_session, tenant)
    data = (await client.get("/analytics/campaigns", params=RANGE, headers=tenant.a)).json()
    assert data["funnel"] == {
        "targets": 4,
        "contacted": 5 - 1,
        "replied": 2,
        "interested": 1,
        "converted": 1,
        "response_rate": 0.5,
        "interest_rate": 0.25,
        "conversion_rate": 0.25,
    }
    [email] = data["by_channel"]
    assert (email["sent"], email["bounced"], email["replies"], email["interested"]) == (4, 1, 2, 1)
    [row] = data["by_campaign"]
    assert row == {
        "campaign_id": str(campaign.id),
        "name": "Patna schools",
        "contacted": 4,
        "replied": 2,
        "interested": 1,
        "response_rate": 0.5,
    }
    series = {d["day"]: d for d in data["series"]}
    assert series["2026-12-10"]["sent"] == 4 and series["2026-12-11"]["replies"] == 2
    assert len(data["series"]) == 12

    # Filters: another channel has nothing, and the other workspace sees nothing.
    whatsapp = (
        await client.get(
            "/analytics/campaigns", params={**RANGE, "channel": "whatsapp"}, headers=tenant.a
        )
    ).json()
    assert whatsapp["funnel"]["contacted"] == 0 and whatsapp["funnel"]["response_rate"] is None
    other = (await client.get("/analytics/campaigns", params=RANGE, headers=tenant.b)).json()
    assert other["funnel"]["contacted"] == 0

    exported = await client.get(
        "/analytics/export", params={**RANGE, "report": "campaigns"}, headers=tenant.a
    )
    assert exported.status_code == 200 and exported.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert rows == [{k: str(v) for k, v in row.items()}]


async def test_a_corrected_label_changes_accuracy(client, tenant, db_session):
    await seeded(db_session, tenant)
    before = (await client.get("/analytics/quality", params=RANGE, headers=tenant.a)).json()
    assert before["classification"]["classified"] == 3
    assert before["classification"]["accuracy"] == round(2 / 3, 4)
    assert before["classification"]["corrections"] == [
        {"from": "question", "to": "not_interested", "count": 1}
    ]
    row = await db_session.scalar(
        select(MessageClassification).where(MessageClassification.label == "interested")
    )
    row.corrected_label = "pricing_request"
    await db_session.commit()
    after = (await client.get("/analytics/quality", params=RANGE, headers=tenant.a)).json()
    assert after["classification"]["accuracy"] == round(1 / 3, 4)


async def test_estimate_accuracy(client, tenant, db_session):
    _, orgs = await seeded(db_session, tenant)
    client_row = await clients.active_client(db_session, tenant.ws_a, orgs[0][0].id)
    db_session.add(
        Project(
            workspace_id=tenant.ws_a,
            client_id=client_row.id,
            organization_id=orgs[0][0].id,
            name="Attendance",
            estimate_days=10,
            actual_days=12,
        )
    )
    await db_session.commit()
    data = (await client.get("/analytics/quality", params=RANGE, headers=tenant.a)).json()
    assert data["estimates"]["mean_ratio"] == 1.2


async def test_ledger_total_equals_tracked_executions(client, tenant, db_session):
    _, orgs = await seeded(db_session, tenant)
    amounts = [Decimal("0.01234567"), Decimal("0.5"), Decimal("0.00000123")]
    for amount in amounts:
        db_session.add(
            AgentExecution(
                workspace_id=tenant.ws_a,
                agent="test.agent",
                status="succeeded",
                cost_usd=amount,
                started_at=AT,
                entity_type="organization",
                entity_id=orgs[0][0].id,
            )
        )
    await db_session.commit()
    first = (await client.post("/analytics/costs/sync", headers=tenant.a)).json()
    again = (await client.post("/analytics/costs/sync", headers=tenant.a)).json()
    # Executions and every email handed to the provider (a bounce is billed too), once.
    assert first["added"] == 3 + 5 and again["added"] == 0

    ledger = sum(
        await db_session.scalars(select(CostEntry.amount).where(CostEntry.category == "inference"))
    )
    assert ledger == sum(amounts)
    summary = (await client.get("/analytics/costs", params=RANGE, headers=tenant.a)).json()
    usd = next(c for c in summary["currencies"] if c["currency"] == "USD")
    email_cost = Decimal(str(get_settings().email_cost_usd)) * 5
    assert Decimal(usd["total"]) == (sum(amounts) + email_cost).quantize(Decimal("0.0001"))
    assert summary["qualified_prospects"] == 1 and summary["clients"] == 1
    assert usd["per_client"] == str(Decimal(usd["total"]).quantize(Decimal("0.01")))

    manual = await client.post(
        "/analytics/costs",
        json={"occurred_on": "2026-12-05", "amount": 1500, "currency": "INR", "note": "Leads list"},
        headers=tenant.a,
    )
    assert manual.status_code == 201
    summary = (await client.get("/analytics/costs", params=RANGE, headers=tenant.a)).json()
    inr = next(c for c in summary["currencies"] if c["currency"] == "INR")
    assert Decimal(inr["total"]) == Decimal(1500)
    exported = await client.get(
        "/analytics/export", params={**RANGE, "report": "costs"}, headers=tenant.a
    )
    assert "2026-12-05,INR" in exported.text


async def test_a_failed_job_shows_in_monitoring(client, tenant, db_session):
    db_session.add(
        Job(
            workspace_id=tenant.ws_a,
            type="send_email",
            status="failed",
            error="Provider timed out",
            attempts=3,
            finished_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    data = (await client.get("/settings/monitoring", headers=tenant.a)).json()
    assert data["jobs"]["failures_24h"] == 1
    [failure] = data["recent_failures"]
    assert (failure["type"], failure["error"]) == ("send_email", "Provider timed out")
    assert data["budget"]["daily_ai_budget_usd"] > 0
    other = (await client.get("/settings/monitoring", headers=tenant.b)).json()
    assert other["recent_failures"] == []


async def test_sms_cost_comes_from_the_send(db_session, tenant):
    org, person = await org_with_contact(db_session, tenant.ws_a)
    await message(db_session, org, person, "outbound", at=AT, channel="sms", data={"cost_inr": 0.5})
    await message(db_session, org, person, "outbound", at=AT, channel="whatsapp", provider="manual")
    await db_session.commit()
    assert await costs.sync(db_session, tenant.ws_a, get_settings()) == 1
    row = await db_session.scalar(select(CostEntry))
    assert (row.category, row.currency, row.amount) == ("sms", "INR", Decimal("0.5"))
    assert await db_session.scalar(select(CommunicationLog.id).limit(1)) is not None
