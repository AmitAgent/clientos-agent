"""Clients, projects and support (18A-18H): conversion keeps history and can be reverted, the
client timeline, feedback publishing permission, projects from proposals, billing permissions
and reminders, tickets and renewals, the Client Success summary with citations, and existing-
client routing."""

import json
import uuid
from datetime import date

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.integrations.embeddings.fake import FakeEmbeddingProvider
from app.integrations.llm.fake import FakeLLMClient
from app.integrations.vector.memory import MemoryVectorStore
from app.models.builder import ImpactEstimate, SoftwareBlueprint, SolutionProposal
from app.models.campaign import Campaign, CampaignTarget
from app.models.client import ClientRelationshipEntry
from app.models.communication import CommunicationLog
from app.models.intervention import HumanIntervention
from app.models.lead import Lead
from app.models.message_draft import MessageDraft
from app.models.notification import Notification
from app.models.support_ticket import SupportTicket
from app.models.workspace import WorkspaceMember
from app.services import client_memory, clients, communications, leads, projects
from app.services.auth import create_user
from app.services.conversation_pipeline import process_inbound
from app.services.conversations import ConversationDeps
from app.services.knowledge import KnowledgeDeps
from app.services.security import create_access_token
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
from tests.helpers.conversation import conversation_llm, label

BLUEPRINT = {
    "title": "Sunrise school office system",
    "summary": "Attendance and fees in one simple system.",
    "modules": [
        {"name": "Attendance", "purpose": "Mark attendance and alert parents"},
        {"name": "Fees", "purpose": "Receipts and reminders"},
    ],
    "integrations": [{"name": "WhatsApp", "purpose": "Parent messages"}],
    "automation_triggers": [
        {"name": "Absence alert", "module": "Attendance", "when": "absent", "action": "Message"}
    ],
    "delivery_phases": [
        {"name": "Phase 1", "modules": ["Attendance"], "goal": "Attendance live"},
        {"name": "Phase 2", "modules": ["Fees"], "goal": "Fees live"},
    ],
}
EFFORT = {
    "low": 10,
    "base": 14,
    "high": 20,
    "items": [
        {"kind": "module (medium)", "name": "Attendance", "person_days": {"base": 5}},
        {"kind": "module (small)", "name": "Fees", "person_days": {"base": 3}},
        {"kind": "integration", "name": "WhatsApp", "person_days": {"base": 2}},
        {"kind": "automation trigger", "name": "Absence alert", "person_days": {"base": 1}},
        {"kind": "overhead", "name": "Setup", "share": {"base": 0.2}},
    ],
}


async def interested_lead(db_session, workspace_id, name="Sunrise Public School"):
    org, person = await org_with_contact(db_session, workspace_id, name=name)
    lead = await leads.ensure_lead(db_session, org)
    await leads.move_stage(db_session, lead, "contacted")
    await leads.move_stage(db_session, lead, "interested")
    await communications.record_message(
        db_session,
        org,
        channel="email",
        direction="inbound",
        body="Yes, we are interested in the attendance system.",
        contact=person,
        address=person.email,
        provider="test",
        provider_message_id=f"m-{uuid.uuid4().hex}",
    )
    await db_session.commit()
    return org, person, lead


async def approved_proposal(db_session, org):
    blueprint = SoftwareBlueprint(
        workspace_id=org.workspace_id, organization_id=org.id, title="Blueprint", content=BLUEPRINT
    )
    db_session.add(blueprint)
    await db_session.flush()
    estimate = ImpactEstimate(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        blueprint_id=blueprint.id,
        build_effort=EFFORT,
    )
    db_session.add(estimate)
    await db_session.flush()
    proposal = SolutionProposal(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        blueprint_id=blueprint.id,
        estimate_id=estimate.id,
        title="Attendance and fees",
        status="approved",
    )
    db_session.add(proposal)
    await db_session.commit()
    return proposal


async def converted(client, tenant, db_session, **body):
    org, person, lead = await interested_lead(db_session, tenant.ws_a)
    resp = await client.post(f"/leads/{lead.id}/convert", json=body, headers=tenant.a)
    assert resp.status_code == 201, resp.text
    return org, person, lead, resp.json()


# --- 18A, 18B: conversion and the timeline -----------------------------------------------------


async def test_conversion_keeps_history_and_can_be_reverted(client, tenant, db_session):
    org, person, lead, row = await converted(client, tenant, db_session, note="Signed the order")
    await db_session.refresh(lead)
    assert lead.stage == "converted" and row["converted_from_stage"] == "interested"

    detail = (await client.get(f"/clients/{row['id']}", headers=tenant.a)).json()
    assert [c["contact_id"] for c in detail["contacts"]] == [str(person.id)]
    assert detail["contacts"][0]["is_primary"] is True

    timeline = (await client.get(f"/clients/{row['id']}/timeline", headers=tenant.a)).json()
    kinds = {i["kind"] for i in timeline}
    assert {"history.converted", "lead", "message"} <= kinds
    message = next(i for i in timeline if i["kind"] == "message")
    assert await db_session.get(CommunicationLog, uuid.UUID(message["ref_id"])) is not None
    # Every earlier message and activity is still reachable where it was.
    assert (await client.get(f"/leads/{lead.id}", headers=tenant.a)).status_code == 200
    assert (await client.get(f"/clients/{row['id']}", headers=tenant.b)).status_code == 404

    again = await client.post(f"/leads/{lead.id}/convert", json={}, headers=tenant.a)
    assert again.status_code == 409

    short = await client.post(
        f"/clients/{row['id']}/revert", json={"reason": "no"}, headers=tenant.a
    )
    assert short.status_code == 422
    resp = await client.post(
        f"/clients/{row['id']}/revert", json={"reason": "Order was cancelled"}, headers=tenant.a
    )
    assert resp.status_code == 200 and resp.json()["status"] == "reverted"
    await db_session.refresh(lead)
    assert lead.stage == "interested"
    listed = (await client.get("/clients", headers=tenant.a)).json()
    assert listed["total"] == 0
    with_reverted = (
        await client.get("/clients", params={"include_reverted": True}, headers=tenant.a)
    ).json()
    assert with_reverted["total"] == 1

    # After a revert it can be converted again (one live client per organization).
    assert (
        await client.post(f"/leads/{lead.id}/convert", json={}, headers=tenant.a)
    ).status_code == 201


async def test_only_an_interested_lead_converts(client, tenant, db_session):
    org, _ = await org_with_contact(db_session, tenant.ws_a)
    lead = await leads.ensure_lead(db_session, org)
    await db_session.commit()
    resp = await client.post(f"/leads/{lead.id}/convert", json={}, headers=tenant.a)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "not_convertible"


async def test_client_search(client, tenant, db_session):
    await converted(client, tenant, db_session)
    found = (await client.get("/clients", params={"q": "sunrise"}, headers=tenant.a)).json()
    assert [c["name"] for c in found["items"]] == ["Sunrise Public School"]
    none = (await client.get("/clients", params={"q": "zzz"}, headers=tenant.a)).json()
    assert none["total"] == 0


# --- 18C: feedback -------------------------------------------------------------------------------


async def test_only_permitted_feedback_is_exported(client, tenant, db_session):
    _, _, _, row = await converted(client, tenant, db_session)
    base = f"/clients/{row['id']}"
    internal = await client.post(
        f"{base}/feedback",
        json={"kind": "internal", "body": "Slow to pay, but friendly."},
        headers=tenant.a,
    )
    assert internal.status_code == 201
    refused = await client.post(
        f"{base}/feedback",
        json={"kind": "internal", "body": "x", "publish_permitted": True, "verified": True},
        headers=tenant.a,
    )
    assert refused.status_code == 422
    unpermitted = await client.post(
        f"{base}/feedback",
        json={"body": "The attendance app saves us an hour a day.", "rating": 5},
        headers=tenant.a,
    )
    assert unpermitted.status_code == 201
    nothing = await client.get(f"{base}/case-study", headers=tenant.a)
    assert nothing.status_code == 409

    incomplete = await client.post(
        f"{base}/feedback",
        json={"body": "Great team.", "verified": True, "publish_permitted": True},
        headers=tenant.a,
    )
    assert incomplete.status_code == 422 and incomplete.json()["error"]["code"] == (
        "permission_incomplete"
    )
    permitted = await client.post(
        f"{base}/feedback",
        json={
            "body": "Fee collection is finally simple.",
            "author_name": "Mr Rao",
            "author_role": "Principal",
            "verified": True,
            "publish_permitted": True,
            "publish_scope": "case_study",
            "permission_date": "2026-12-10",
            "permission_by": "Mr Rao, by email",
        },
        headers=tenant.a,
    )
    assert permitted.status_code == 201, permitted.text
    study = (await client.get(f"{base}/case-study", headers=tenant.a)).json()
    assert study["feedback_ids"] == [permitted.json()["id"]]
    assert "Fee collection is finally simple." in study["markdown"]
    assert "Slow to pay" not in study["markdown"] and "an hour a day" not in study["markdown"]
    # Permission for case studies is not permission for the website.
    website = await client.get(f"{base}/case-study", params={"scope": "website"}, headers=tenant.a)
    assert website.status_code == 409

    withdrawn = await client.patch(
        f"{base}/feedback/{permitted.json()['id']}",
        json={"withdraw_permission": True},
        headers=tenant.a,
    )
    assert withdrawn.status_code == 200 and withdrawn.json()["permission_withdrawn_at"]
    assert (await client.get(f"{base}/case-study", headers=tenant.a)).status_code == 409


# --- 18D: projects -------------------------------------------------------------------------------


async def test_project_from_a_proposal_carries_its_requirements(client, tenant, db_session):
    org, _, lead = await interested_lead(db_session, tenant.ws_a)
    proposal = await approved_proposal(db_session, org)
    row = (await client.post(f"/leads/{lead.id}/convert", json={}, headers=tenant.a)).json()
    assert row["proposal_id"] == str(proposal.id)

    resp = await client.post(
        f"/clients/{row['id']}/projects", json={"proposal_id": str(proposal.id)}, headers=tenant.a
    )
    assert resp.status_code == 201, resp.text
    project = resp.json()
    assert project["estimate_days"] == 14 and project["blueprint_id"]
    titles = [(r["title"], r["source"], r["estimate_days"]) for r in project["requirements"]]
    assert titles == [
        ("Attendance", "blueprint:module", 5),
        ("Fees", "blueprint:module", 3),
        ("WhatsApp", "blueprint:integration", 2),
        ("Absence alert", "blueprint:automation", 1),
    ]
    assert [m["title"] for m in project["milestones"]] == ["Phase 1", "Phase 2"]
    assert project["delivered"] == []

    first = project["requirements"][0]
    done = await client.patch(
        f"/projects/{project['id']}/requirements/{first['id']}",
        json={"status": "delivered", "actual_days": 6},
        headers=tenant.a,
    )
    assert done.status_code == 200 and done.json()["delivered_at"]
    detail = (await client.get(f"/projects/{project['id']}", headers=tenant.a)).json()
    assert [r["title"] for r in detail["delivered"]] == ["Attendance"]
    assert detail["actual_days"] == 6

    draft = SolutionProposal(
        workspace_id=org.workspace_id, organization_id=org.id, title="Draft", status="draft"
    )
    db_session.add(draft)
    await db_session.commit()
    refused = await client.post(
        f"/clients/{row['id']}/projects", json={"proposal_id": str(draft.id)}, headers=tenant.a
    )
    assert refused.status_code == 409


# --- 18E: billing --------------------------------------------------------------------------------


async def member(db_session, workspace_id, role):
    user = await create_user(db_session, f"{role}@example.com", "a-long-password-1", role)
    db_session.add(WorkspaceMember(workspace_id=workspace_id, user_id=user.id, role=role))
    await db_session.commit()
    token = create_access_token(user.id, get_settings())
    return {"Authorization": f"Bearer {token}", "X-Workspace-Id": str(workspace_id)}


async def test_billing_permissions_payments_and_overdue_reminder(client, tenant, db_session):
    _, _, _, row = await converted(client, tenant, db_session)
    viewer = await member(db_session, tenant.ws_a, "viewer")
    sales = await member(db_session, tenant.ws_a, "sales")
    body = {
        "number": "INV-001",
        "amount": "50000.00",
        "due_on": "2026-12-01",
        "issue": True,
        "description": "Phase 1",
    }
    assert (
        await client.post(f"/clients/{row['id']}/invoices", json=body, headers=sales)
    ).status_code == 403
    created = await client.post(f"/clients/{row['id']}/invoices", json=body, headers=tenant.a)
    assert created.status_code == 201, created.text
    invoice = created.json()
    assert invoice["status"] == "issued" and invoice["overdue"] is True

    # The viewer cannot see amounts; sales can read but not record.
    assert (await client.get("/invoices", headers=viewer)).status_code == 403
    assert [i["amount"] for i in (await client.get("/invoices", headers=sales)).json()] == [
        "50000.00"
    ]
    assert "amount" not in json.dumps(
        (await client.get(f"/clients/{row['id']}", headers=viewer)).json()
    )
    duplicate = await client.post(f"/clients/{row['id']}/invoices", json=body, headers=tenant.a)
    assert duplicate.status_code == 409

    # Overdue: the owner is told once.
    assert await projects.remind_overdue(db_session, on=date(2026, 12, 13)) == 1
    assert await projects.remind_overdue(db_session, on=date(2026, 12, 14)) == 0
    note = await db_session.scalar(
        select(Notification).where(Notification.kind == "invoice_overdue")
    )
    assert note is not None and note.user_id == tenant.user.id and note.urgency == "high"

    pay = f"/invoices/{invoice['id']}/payments"
    part = await client.post(
        pay, json={"amount": "20000", "paid_on": "2026-12-12", "method": "upi"}, headers=tenant.a
    )
    assert part.status_code == 201 and part.json()["status"] == "partly_paid"
    assert part.json()["paid"] == "20000.00"
    over = await client.post(
        pay, json={"amount": "40000", "paid_on": "2026-12-13"}, headers=tenant.a
    )
    assert over.status_code == 422
    rest = await client.post(
        pay, json={"amount": "30000", "paid_on": "2026-12-13"}, headers=tenant.a
    )
    assert rest.json()["status"] == "paid" and rest.json()["overdue"] is False


# --- 18F: support --------------------------------------------------------------------------------


async def test_ticket_lifecycle_and_renewal_reminder(client, tenant, db_session):
    _, _, _, row = await converted(client, tenant, db_session)
    ticket = (
        await client.post(
            f"/clients/{row['id']}/tickets",
            json={"title": "Report does not print", "priority": "high"},
            headers=tenant.a,
        )
    ).json()
    move = f"/support/tickets/{ticket['id']}/move"
    assert (await client.post(move, json={"status": "in_progress"}, headers=tenant.a)).json()[
        "status"
    ] == "in_progress"
    no_resolution = await client.post(move, json={"status": "resolved"}, headers=tenant.a)
    assert no_resolution.status_code == 422
    resolved = await client.post(
        move, json={"status": "resolved", "resolution": "Printer driver updated."}, headers=tenant.a
    )
    assert resolved.json()["resolved_at"]
    assert (
        await client.post(move, json={"status": "waiting"}, headers=tenant.a)
    ).status_code == 422
    closed = await client.post(move, json={"status": "closed"}, headers=tenant.a)
    assert closed.json()["status"] == "closed"
    reopened = await client.post(move, json={"status": "open"}, headers=tenant.a)
    assert reopened.json()["status"] == "open" and reopened.json()["closed_at"] is None
    history = list(
        await db_session.scalars(
            select(ClientRelationshipEntry.summary).where(ClientRelationshipEntry.kind == "ticket")
        )
    )
    assert any("Printer driver updated." in h for h in history)  # linked to the client

    soon = date(2026, 12, 20)
    resp = await client.post(
        f"/clients/{row['id']}/renewals",
        json={"kind": "hosting", "description": "Server hosting", "renews_on": soon.isoformat()},
        headers=tenant.a,
    )
    assert resp.status_code == 201
    await client.post(
        f"/clients/{row['id']}/renewals",
        json={"kind": "domain", "description": "Domain", "renews_on": "2027-06-01"},
        headers=tenant.a,
    )
    assert await projects.remind_renewals(db_session, on=date(2026, 12, 13)) == 1
    assert await projects.remind_renewals(db_session, on=date(2026, 12, 14)) == 0
    note = await db_session.scalar(select(Notification).where(Notification.kind == "renewal_due"))
    assert note is not None and "7 days" in note.title


# --- 18G: Client Success summary ------------------------------------------------------------


def memory_deps():
    settings = get_settings().model_copy(
        update={"vector_collection_prefix": f"cm_{uuid.uuid4().hex[:8]}"}
    )
    return KnowledgeDeps(settings, MemoryVectorStore(), FakeEmbeddingProvider(dimensions=64))


def summary_llm(pick):
    """Cites the ids ``pick`` chooses from the prompt, plus one invented id."""

    def answer(messages):
        prompt = messages[-1].content
        ids = [line.split("]")[0][1:] for line in prompt.splitlines() if line.startswith("[")]
        chosen = pick(ids, prompt)
        return json.dumps(
            {
                "summary": "Attendance was delivered and a printing issue is open.",
                "citations": [*chosen, "history:invented"],
                "suggestions": [
                    {
                        "title": "Offer the fees module",
                        "rationale": "Attendance went well.",
                        "cites": chosen[:1],
                    }
                ],
            }
        )

    return FakeLLMClient([answer] * 3)


async def test_summary_cites_real_history_of_this_client_only(client, tenant, db_session, sessions):
    org, _, lead = await interested_lead(db_session, tenant.ws_a)
    mine = await clients.convert(db_session, lead, user_id=None)
    await projects.open_ticket(db_session, mine, title="Report does not print")
    other_org, _, other_lead = await interested_lead(db_session, tenant.ws_a, name="Hill View")
    other = await clients.convert(db_session, other_lead, user_id=None)
    await projects.open_ticket(db_session, other, title="Hill View secret ticket")
    await db_session.commit()

    deps = memory_deps()
    seen: list[str] = []

    def pick(ids, prompt):
        seen.append(prompt)
        return [i for i in ids if i.startswith("ticket:")] + [ids[-1]]

    result = await client_memory.client_summary(
        db_session, mine, deps, summary_llm(pick), session_factory=sessions
    )
    assert "Hill View" not in seen[0]  # client filter
    cited = {c["item_id"] for c in result.citations}
    assert "history:invented" not in cited and cited
    tickets = list(await db_session.scalars(select(SupportTicket.id)))
    for citation in result.citations:
        kind, _, record = citation["item_id"].partition(":")
        if kind == "ticket":
            assert uuid.UUID(record) in tickets
            assert citation["ref_type"] == "ticket"
        else:
            entry = await db_session.get(ClientRelationshipEntry, uuid.UUID(record))
            assert entry is not None and entry.client_id == mine.id
    assert result.suggestions[0]["basis"] == "hypothesis"

    # An answer that cites nothing real is refused.
    with pytest.raises(Exception, match="cited none"):
        await client_memory.client_summary(
            db_session, mine, deps, summary_llm(lambda ids, p: []), session_factory=sessions
        )


# --- 18H: existing-client routing -------------------------------------------------------------


async def test_a_message_from_a_client_gets_client_care_not_sales(
    client, tenant, db_session, sessions, jobs
):
    org, person, lead = await interested_lead(db_session, tenant.ws_a)
    active = await clients.convert(db_session, lead, user_id=None)
    await db_session.commit()
    log = await communications.record_message(
        db_session,
        org,
        channel="email",
        direction="inbound",
        body="The attendance report shows the wrong date. Can you check?",
        contact=person,
        address=person.email,
        subject="Report problem",
        provider="test",
        provider_message_id="m-client-1",
    )
    await db_session.commit()
    llm = conversation_llm(label("question", 0.9))
    deps = ConversationDeps(settings=get_settings(), llm=llm, session_factory=sessions)
    result = await process_inbound(db_session, tenant.ws_a, log.id, deps)

    steps = [a["step"] for a in result["actions"]]
    assert {"step": "route", "branch": "client", "label": "question"} in result["actions"]
    assert "client" in steps and "qualification" not in steps
    drafts = list(await db_session.scalars(select(MessageDraft)))
    assert [d.kind for d in drafts] == ["client_success"]
    assert drafts[0].status == "pending_approval" and "support request" in drafts[0].body
    ticket = await db_session.scalar(select(SupportTicket))
    assert ticket.client_id == active.id and ticket.communication_log_id == log.id
    flagged = await db_session.scalar(select(HumanIntervention))
    assert flagged.reason == "client_message"
    lead = await db_session.get(Lead, lead.id)
    assert lead.stage == "converted"  # no sales stage moves


async def test_acquisition_campaigns_skip_active_clients(client, tenant, db_session):
    org, _, lead = await interested_lead(db_session, tenant.ws_a)
    await clients.convert(db_session, lead, user_id=None)
    await db_session.commit()
    campaign = Campaign(workspace_id=tenant.ws_a, name="Schools", channel="email", status="draft")
    db_session.add(campaign)
    await db_session.commit()
    resp = await client.post(
        f"/campaigns/{campaign.id}/targets",
        json={"organization_ids": [str(org.id)]},
        headers=tenant.a,
    )
    assert resp.status_code in (200, 201), resp.text
    target = await db_session.scalar(select(CampaignTarget))
    assert target.status == "skipped" and "active client" in target.skip_reason

    # And the send policy refuses a sales message drafted anyway.
    draft = MessageDraft(
        workspace_id=tenant.ws_a,
        organization_id=org.id,
        channel="email",
        body="Hello",
        status="approved",
        kind="first_touch",
    )
    db_session.add(draft)
    await db_session.commit()
    result = (await client.post(f"/drafts/{draft.id}/queue", headers=tenant.a)).json()
    assert "not_a_client" in [r["rule"] for r in result["decision"]["rules"] if not r["ok"]]
