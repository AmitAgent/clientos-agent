"""Tenant isolation across the whole API (14F).

Workspace A runs the MVP flow (14D), which leaves one of nearly every kind of record behind. Then
every route with a path parameter is called as workspace B (the same user, a member of both),
with A's ids filled in, for every method. None may succeed, and no answer may carry A's data.
Afterwards A's records are all still there and readable by A.

A route whose path parameter has no mapping fails the test, so a new route cannot skip the check.
"""

import re
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.main import create_app
from app.models import (
    AssistedTask,
    BuilderRun,
    Call,
    Campaign,
    CampaignTarget,
    Client,
    ClientFeedback,
    CommunicationChannel,
    ConversationSession,
    Demo,
    DiscoveryRun,
    HumanIntervention,
    Invoice,
    Job,
    KnowledgeDocument,
    Lead,
    MessageClassification,
    MessageDraft,
    Notification,
    Organization,
    OrganizationContact,
    OrganizationMerge,
    OrganizationResearch,
    OrganizationWorkflow,
    PipelineRun,
    Project,
    ProjectMilestone,
    ProjectRequirement,
    ResearchClaim,
    ServiceRenewal,
    SmsTemplate,
    SoftwareOpportunity,
    SolutionProposal,
    SupportTicket,
    SuppressionRecord,
    UnmatchedEmail,
    UnmatchedInbound,
    WhatsAppTemplate,
)
from app.models.workspace import WorkspaceMember
from tests.e2e import test_mvp_flow as mvp
from tests.e2e.test_mvp_flow import (  # noqa: F401  fixtures and the flow
    DAYTIME,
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

# Path parameter -> the model whose row it names. ``run_id`` depends on the route.
MODELS = {
    "org_id": Organization,
    "organization_id": Organization,
    "contact_id": OrganizationContact,
    "lead_id": Lead,
    "campaign_id": Campaign,
    "target_id": CampaignTarget,
    "draft_id": MessageDraft,
    "channel_id": CommunicationChannel,
    "conversation_id": ConversationSession,
    "classification_id": MessageClassification,
    "intervention_id": HumanIntervention,
    "notification_id": Notification,
    "demo_id": Demo,
    "document_id": KnowledgeDocument,
    "job_id": Job,
    "claim_id": ResearchClaim,
    "workflow_id": OrganizationWorkflow,
    "opportunity_id": SoftwareOpportunity,
    "proposal_id": SolutionProposal,
    "suppression_id": SuppressionRecord,
    "task_id": AssistedTask,
    "template_id": WhatsAppTemplate,
    "merge_id": OrganizationMerge,
    "row_id": UnmatchedEmail,
    "member_id": WorkspaceMember,
    "call_id": Call,
    "client_id": Client,
    "feedback_id": ClientFeedback,
    "project_id": Project,
    "requirement_id": ProjectRequirement,
    "milestone_id": ProjectMilestone,
    "invoice_id": Invoice,
    "ticket_id": SupportTicket,
    "renewal_id": ServiceRenewal,
}
RUNS = {
    "/discovery/": DiscoveryRun,
    "/research/": OrganizationResearch,
    "/builder/": BuilderRun,
    "/pipeline/": PipelineRun,
}
# Parameters that are not record ids.
FIXED = {"stage": "workflows", "kind": "email", "key": "database", "industry": "education"}
# Routes with no workspace data behind their parameters.
GLOBAL = {
    "/industry-packs/{industry}",
    "/settings/integrations/{key}/test",
    # Provider webhooks: no sign-in, a shared secret; {provider} names an adapter.
    "/webhooks/voice/{provider}",
    "/webhooks/sms/{provider}",
}
PARAM = re.compile(r"\{(\w+)\}")


# Parameter names shared by two record types, told apart by the path.
BY_PATH = {
    "/sms/templates/": SmsTemplate,
    "/communications/inbound/": UnmatchedInbound,
}


def model_for(path: str, name: str):
    for prefix, model in BY_PATH.items():
        if prefix in path:
            return model
    if name == "run_id":
        return next(model for prefix, model in RUNS.items() if prefix in path)
    if name not in MODELS:
        raise AssertionError(f"{path}: no mapping for path parameter '{name}'")
    return MODELS[name]


async def any_row_id(db_session, model, workspace_id):
    return await db_session.scalar(
        select(model.id).where(model.workspace_id == workspace_id).limit(1)
    )


@pytest.fixture
async def workspace_a(client, tenant, db_session, world, knowledge, jobs):  # noqa: F811
    await mvp.test_mvp_flow_from_new_organization_to_owner_notification(
        client, tenant, db_session, world, knowledge, jobs
    )
    org = await db_session.scalar(
        select(Organization).where(Organization.workspace_id == tenant.ws_a)
    )
    # A few records the flow does not make.
    contact = await db_session.scalar(
        select(OrganizationContact).where(OrganizationContact.organization_id == org.id)
    )
    resp = await client.post(
        "/suppressions",
        headers=tenant.a,
        json={
            "identifier_type": "email",
            "value": "old@sunrise.example.in",
            "reason": "Asked us to stop.",
        },
    )
    assert resp.status_code == 201, resp.text
    lead = await db_session.scalar(select(Lead).where(Lead.organization_id == org.id))
    db_session.add(
        Demo(
            workspace_id=tenant.ws_a,
            organization_id=org.id,
            lead_id=lead.id,
            contact_id=contact.id,
            scheduled_at=DAYTIME + timedelta(days=3),
        )
    )
    await db_session.commit()
    return org


async def test_workspace_b_cannot_reach_anything_of_workspace_a(
    client, tenant, db_session, workspace_a
):
    org = workspace_a
    spec = create_app().openapi()["paths"]
    checked, missing = 0, []
    for path, operations in spec.items():
        names = PARAM.findall(path)
        if not names or path in GLOBAL:
            continue
        values: dict[str, str] = {}
        for name in names:
            if name in FIXED:
                values[name] = FIXED[name]
                continue
            model = model_for(path, name)
            found = await any_row_id(db_session, model, tenant.ws_a)
            if found is None:
                missing.append(f"{path}:{name}")
                found = uuid.uuid4()
            values[name] = str(found)
        url = path.format(**values)
        for method in operations:
            if method not in {"get", "post", "put", "patch", "delete"}:
                continue
            kwargs = {"json": {}} if method in {"post", "put", "patch"} else {}
            resp = await client.request(method.upper(), url, headers=tenant.b, **kwargs)
            checked += 1
            assert resp.status_code in {400, 403, 404, 409, 422}, (
                f"{method.upper()} {path} as workspace B: {resp.status_code} {resp.text[:300]}"
            )
            body = resp.text
            assert org.name not in body, f"{method.upper()} {path} leaked the organization name"
            assert "office@sunrise.example.in" not in body, f"{method.upper()} {path} leaked"
    assert checked > 100
    print(f"checked {checked} calls; random ids for: {sorted(set(missing))}")
    # Records the flow did not make are still checked with a random id (404); list them so a
    # gap in coverage is visible, but keep the core ones mandatory.
    core = {"org_id", "lead_id", "campaign_id", "draft_id", "intervention_id", "proposal_id"}
    assert not [m for m in missing if m.split(":")[1] in core], missing

    # Nothing of A's was changed or deleted along the way.
    resp = await client.get(f"/organizations/{org.id}", headers=tenant.a)
    assert resp.status_code == 200 and resp.json()["name"] == org.name
    for model in (Lead, Campaign, MessageDraft, HumanIntervention, SolutionProposal):
        assert await any_row_id(db_session, model, tenant.ws_a) is not None, model.__name__


async def test_lists_in_workspace_b_show_nothing_of_a(client, tenant, workspace_a):
    for path in (
        "/organizations",
        "/leads",
        "/campaigns",
        "/drafts",
        "/conversations",
        "/interventions",
        "/pipeline/runs",
        "/suppressions",
        "/knowledge/documents",
        "/demos",
    ):
        resp = await client.get(path, headers=tenant.b)
        assert resp.status_code == 200, f"{path}: {resp.status_code} {resp.text[:200]}"
        assert workspace_a.name not in resp.text, path
        assert "office@sunrise.example.in" not in resp.text, path
    overview = (await client.get("/overview", headers=tenant.b)).json()
    assert overview["organizations"] == 0 and overview["messages"]["sent"] == 0
