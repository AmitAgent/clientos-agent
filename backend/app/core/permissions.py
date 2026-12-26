"""Role-based access control (15A).

Every workspace member has one role. A role grants a set of permissions, and every API route
needs exactly one permission, listed in ``ROUTES`` below. ``require_permission`` is a router
dependency: it looks up the matched route in ``ROUTES`` and answers 403 when the caller's role
lacks the permission. A route missing from the table is refused (fail closed) and fails the
matrix test in ``tests/security/test_permissions.py``, so a new route cannot skip the check.

Routes that need no sign-in (health, login, webhooks, public unsubscribe, the realtime socket
which checks its own ticket) are listed in ``PUBLIC``, and ``GET /auth/me`` (a session but no
workspace) in ``SIGNED_IN``; neither gets the dependency.

The matrix is documented in docs/SECURITY.md; ``python -m scripts.permission_matrix`` prints it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated

from fastapi import Depends, Request
from fastapi.routing import APIRoute

from app.api.deps import CurrentMember
from app.core.errors import AppError


class Role(StrEnum):
    OWNER = "owner"
    ADMIN = "admin"
    SALES = "sales"
    VIEWER = "viewer"


class Permission(StrEnum):
    VIEW = "view"  # read anything in the workspace
    RECORDS_EDIT = "records.edit"  # organizations, contacts, leads, research, builder, demos
    OUTREACH_EDIT = "outreach.edit"  # campaigns, targets, drafts, conversations
    OUTREACH_APPROVE = "outreach.approve"  # approve and send messages, approve proposals
    SUPPRESSION_ADD = "suppression.add"
    SUPPRESSION_REMOVE = "suppression.remove"
    INTERVENTIONS_HANDLE = "interventions.handle"
    PIPELINE_RUN = "pipeline.run"
    KNOWLEDGE_MANAGE = "knowledge.manage"
    SETTINGS_MANAGE = "settings.manage"  # channels, policy, integrations, agents, templates
    MEMBERS_MANAGE = "members.manage"
    PRIVACY_MANAGE = "privacy.manage"  # personal data export and erasure (15C)
    AUDIT_VIEW = "audit.view"  # audit log (15B)
    BILLING_VIEW = "billing.view"  # invoice and payment amounts (18E)
    BILLING_MANAGE = "billing.manage"  # create invoices, record payments (18E)


P = Permission

_SALES = {
    P.VIEW,
    P.RECORDS_EDIT,
    P.OUTREACH_EDIT,
    P.OUTREACH_APPROVE,
    P.SUPPRESSION_ADD,
    P.INTERVENTIONS_HANDLE,
    P.PIPELINE_RUN,
    P.BILLING_VIEW,
}
_ADMIN = set(Permission) - {P.AUDIT_VIEW}

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.OWNER: frozenset(Permission),
    Role.ADMIN: frozenset(_ADMIN),
    Role.SALES: frozenset(_SALES),
    Role.VIEWER: frozenset({P.VIEW}),
}


def permissions_for(role: str) -> frozenset[Permission]:
    try:
        return ROLE_PERMISSIONS[Role(role)]
    except ValueError:
        return frozenset()


def has_permission(role: str, permission: Permission) -> bool:
    return permission in permissions_for(role)


# Routes reachable without a workspace member's session. Keyed "METHOD /path".
PUBLIC: frozenset[str] = frozenset(
    {
        "GET /health",
        "GET /version",
        "GET /health/db",
        "GET /metrics",  # its own token (15E)
        "POST /auth/login",
        "POST /webhooks/email/ses",
        "GET /webhooks/whatsapp",
        "POST /webhooks/whatsapp",
        "POST /webhooks/voice/{provider}",
        "POST /webhooks/sms/{provider}",
        "GET /webhooks/meta",
        "POST /webhooks/meta",
        "GET /u/{token}",
        "POST /u/{token}",
    }
)

# Signed-in routes that do not act inside a workspace: they need a valid session only.
SIGNED_IN: frozenset[str] = frozenset({"GET /auth/me"})

# Every other authenticated route and the one permission it needs. Read-only POSTs (searches,
# previews, checks) need only VIEW.
ROUTES: dict[str, Permission] = {
    # Session and workspace
    "GET /workspaces/current": P.VIEW,
    "GET /workspaces/current/members": P.VIEW,
    "POST /workspaces/current/members": P.MEMBERS_MANAGE,
    "PATCH /workspaces/current/members/{member_id}": P.MEMBERS_MANAGE,
    "DELETE /workspaces/current/members/{member_id}": P.MEMBERS_MANAGE,
    "POST /realtime/ticket": P.VIEW,
    "GET /jobs/{job_id}": P.VIEW,
    "GET /overview": P.VIEW,
    # Organizations, contacts, merges, imports, discovery
    "GET /organizations": P.VIEW,
    "POST /organizations": P.RECORDS_EDIT,
    "POST /organizations/check-duplicates": P.VIEW,
    "GET /organizations/{org_id}": P.VIEW,
    "PATCH /organizations/{org_id}": P.RECORDS_EDIT,
    "DELETE /organizations/{org_id}": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/duplicates": P.VIEW,
    "GET /organizations/{org_id}/visit-brief": P.VIEW,
    "POST /organizations/{org_id}/archive": P.RECORDS_EDIT,
    "POST /organizations/{org_id}/unarchive": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/contacts": P.VIEW,
    "POST /organizations/{org_id}/contacts": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/contacts/{contact_id}": P.VIEW,
    "PATCH /organizations/{org_id}/contacts/{contact_id}": P.RECORDS_EDIT,
    "DELETE /organizations/{org_id}/contacts/{contact_id}": P.RECORDS_EDIT,
    "POST /organizations/{org_id}/contacts/{contact_id}/validate-email": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/contacts/{contact_id}/export": P.PRIVACY_MANAGE,
    "POST /organizations/{org_id}/contacts/{contact_id}/erase": P.PRIVACY_MANAGE,
    "POST /organizations/merges/{merge_id}/revert": P.RECORDS_EDIT,
    "POST /organizations/{org_id}/merge": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/merges": P.VIEW,
    "GET /imports/template": P.VIEW,
    "POST /imports/preview": P.VIEW,
    "POST /imports/commit": P.RECORDS_EDIT,
    "GET /imports/{job_id}/errors": P.VIEW,
    "GET /discovery/runs": P.VIEW,
    "POST /discovery/runs": P.RECORDS_EDIT,
    "GET /discovery/runs/{run_id}": P.VIEW,
    # Research and claims
    "GET /agent-executions": P.VIEW,
    "GET /claims": P.VIEW,
    "PATCH /claims/{claim_id}": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/research": P.VIEW,
    "POST /organizations/{org_id}/research": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/research/runs": P.VIEW,
    "GET /organizations/{org_id}/research/runs/{run_id}": P.VIEW,
    "GET /organizations/{org_id}/research/claims": P.VIEW,
    "GET /organizations/{org_id}/research/needs-confirmation": P.VIEW,
    "PATCH /organizations/{org_id}/research/claims/{claim_id}": P.RECORDS_EDIT,
    # Knowledge
    "GET /knowledge/config": P.VIEW,
    "GET /knowledge/documents": P.VIEW,
    "POST /knowledge/documents": P.KNOWLEDGE_MANAGE,
    "GET /knowledge/documents/{document_id}": P.VIEW,
    "DELETE /knowledge/documents/{document_id}": P.KNOWLEDGE_MANAGE,
    "POST /knowledge/documents/{document_id}/reindex": P.KNOWLEDGE_MANAGE,
    "POST /knowledge/documents/{document_id}/approval": P.KNOWLEDGE_MANAGE,
    "POST /knowledge/search": P.VIEW,
    "GET /industry-packs": P.VIEW,
    "GET /industry-packs/{industry}": P.VIEW,
    # Builder and proposals
    "GET /organizations/{org_id}/workflows": P.VIEW,
    "POST /organizations/{org_id}/workflows": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/workflows/{workflow_id}": P.VIEW,
    "PATCH /organizations/{org_id}/workflows/{workflow_id}": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/workflows/{workflow_id}/history": P.VIEW,
    "GET /organizations/{org_id}/builder": P.VIEW,
    "GET /organizations/{org_id}/builder/runs": P.VIEW,
    "GET /organizations/{org_id}/builder/runs/{run_id}": P.VIEW,
    "POST /organizations/{org_id}/builder/{stage}": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/builder/inefficiencies": P.VIEW,
    "GET /organizations/{org_id}/builder/opportunities": P.VIEW,
    "PATCH /organizations/{org_id}/builder/opportunities/{opportunity_id}": P.RECORDS_EDIT,
    "PUT /organizations/{org_id}/builder/opportunities/order": P.RECORDS_EDIT,
    "POST /organizations/{org_id}/builder/opportunities/rescore": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/builder/blueprint": P.VIEW,
    "GET /organizations/{org_id}/builder/blueprints": P.VIEW,
    "GET /organizations/{org_id}/builder/automation": P.VIEW,
    "GET /organizations/{org_id}/builder/impact": P.VIEW,
    "PUT /organizations/{org_id}/builder/impact/overrides": P.RECORDS_EDIT,
    "GET /organizations/{org_id}/builder/proposals": P.VIEW,
    "GET /proposals/{proposal_id}": P.VIEW,
    "PATCH /proposals/{proposal_id}": P.RECORDS_EDIT,
    "POST /proposals/{proposal_id}/overrides": P.RECORDS_EDIT,
    "POST /proposals/{proposal_id}/status": P.OUTREACH_APPROVE,
    "GET /proposals/{proposal_id}/export": P.VIEW,
    # Leads and demos
    "GET /leads/stages": P.VIEW,
    "GET /leads/owners": P.VIEW,
    "GET /leads": P.VIEW,
    "POST /leads": P.RECORDS_EDIT,
    "GET /leads/{lead_id}": P.VIEW,
    "PATCH /leads/{lead_id}": P.RECORDS_EDIT,
    "POST /leads/{lead_id}/stage": P.RECORDS_EDIT,
    "POST /leads/{lead_id}/notes": P.RECORDS_EDIT,
    "GET /leads/{lead_id}/activities": P.VIEW,
    "GET /organizations/{org_id}/lead": P.VIEW,
    "POST /organizations/{organization_id}/demos": P.RECORDS_EDIT,
    "GET /demos": P.VIEW,
    "PATCH /demos/{demo_id}": P.RECORDS_EDIT,
    "GET /demos/{demo_id}/ics": P.VIEW,
    # Suppression
    "GET /suppressions": P.VIEW,
    "POST /suppressions": P.SUPPRESSION_ADD,
    "POST /suppressions/check": P.VIEW,
    "GET /suppressions/{suppression_id}": P.VIEW,
    "POST /suppressions/{suppression_id}/remove": P.SUPPRESSION_REMOVE,
    # Channels and communications
    "GET /organizations/{org_id}/communications": P.VIEW,
    "GET /channels": P.VIEW,
    "POST /channels": P.SETTINGS_MANAGE,
    "PATCH /channels/{channel_id}": P.SETTINGS_MANAGE,
    "GET /communications/unmatched": P.VIEW,
    "POST /communications/ingest": P.SETTINGS_MANAGE,
    "POST /communications/unmatched/{kind}/{row_id}/assign": P.OUTREACH_EDIT,
    "POST /communications/simulate": P.SETTINGS_MANAGE,
    # Campaigns and drafts
    "GET /campaigns": P.VIEW,
    "POST /campaigns": P.OUTREACH_EDIT,
    "GET /campaigns/{campaign_id}": P.VIEW,
    "PATCH /campaigns/{campaign_id}": P.OUTREACH_EDIT,
    "POST /campaigns/{campaign_id}/status": P.OUTREACH_APPROVE,
    "POST /campaigns/{campaign_id}/targets/preview": P.VIEW,
    "GET /campaigns/{campaign_id}/targets": P.VIEW,
    "POST /campaigns/{campaign_id}/targets": P.OUTREACH_EDIT,
    "POST /campaigns/{campaign_id}/targets/recheck": P.OUTREACH_EDIT,
    "DELETE /campaigns/{campaign_id}/targets/{target_id}": P.OUTREACH_EDIT,
    "POST /campaigns/{campaign_id}/drafts/generate": P.OUTREACH_EDIT,
    "POST /campaigns/{campaign_id}/send": P.OUTREACH_APPROVE,
    "GET /drafts": P.VIEW,
    "POST /drafts/approve": P.OUTREACH_APPROVE,
    "GET /drafts/{draft_id}": P.VIEW,
    "PATCH /drafts/{draft_id}": P.OUTREACH_EDIT,
    "GET /drafts/{draft_id}/history": P.VIEW,
    "POST /drafts/{draft_id}/approve": P.OUTREACH_APPROVE,
    "POST /drafts/{draft_id}/reject": P.OUTREACH_EDIT,
    "POST /drafts/{draft_id}/queue": P.OUTREACH_APPROVE,
    "GET /drafts/{draft_id}/decisions": P.VIEW,
    "POST /drafts/{draft_id}/whatsapp-template": P.OUTREACH_EDIT,
    # Conversations
    "GET /conversations": P.VIEW,
    "GET /conversations/{conversation_id}": P.VIEW,
    "PATCH /conversations/{conversation_id}": P.OUTREACH_EDIT,
    "POST /conversations/{conversation_id}/attention/clear": P.OUTREACH_EDIT,
    "POST /conversations/{conversation_id}/reply": P.OUTREACH_EDIT,
    "PATCH /classifications/{classification_id}": P.OUTREACH_EDIT,
    # Settings and deliverability
    "GET /settings/email-auth": P.VIEW,
    "GET /settings/integrations": P.VIEW,
    "POST /settings/integrations/{key}/test": P.SETTINGS_MANAGE,
    "POST /settings/test-email": P.SETTINGS_MANAGE,
    "GET /settings/policy": P.VIEW,
    "PUT /settings/policy": P.SETTINGS_MANAGE,
    "GET /deliverability": P.VIEW,
    # WhatsApp
    "GET /whatsapp/templates": P.VIEW,
    "POST /whatsapp/templates": P.SETTINGS_MANAGE,
    "GET /whatsapp/variables": P.VIEW,
    "POST /whatsapp/templates/sync": P.SETTINGS_MANAGE,
    "PATCH /whatsapp/templates/{template_id}": P.SETTINGS_MANAGE,
    "GET /whatsapp/unmatched": P.VIEW,
    # Assisted tasks
    # Clients, projects, support (18A-18G)
    "POST /leads/{lead_id}/convert": P.RECORDS_EDIT,
    "POST /clients/{client_id}/revert": P.RECORDS_EDIT,
    "GET /clients": P.VIEW,
    "GET /clients/{client_id}": P.VIEW,
    "PATCH /clients/{client_id}": P.RECORDS_EDIT,
    "GET /clients/{client_id}/timeline": P.VIEW,
    "GET /clients/{client_id}/onboarding": P.VIEW,
    "POST /clients/{client_id}/onboarding": P.RECORDS_EDIT,
    "PATCH /clients/{client_id}/onboarding": P.RECORDS_EDIT,
    "PATCH /clients/{client_id}/onboarding/fees": P.BILLING_MANAGE,
    "POST /clients/{client_id}/history": P.RECORDS_EDIT,
    "GET /clients/{client_id}/feedback": P.VIEW,
    "POST /clients/{client_id}/feedback": P.RECORDS_EDIT,
    "PATCH /clients/{client_id}/feedback/{feedback_id}": P.RECORDS_EDIT,
    "GET /clients/{client_id}/case-study": P.VIEW,
    "POST /clients/{client_id}/projects": P.RECORDS_EDIT,
    "GET /projects": P.VIEW,
    "GET /projects/{project_id}": P.VIEW,
    "PATCH /projects/{project_id}": P.RECORDS_EDIT,
    "POST /projects/{project_id}/requirements": P.RECORDS_EDIT,
    "PATCH /projects/{project_id}/requirements/{requirement_id}": P.RECORDS_EDIT,
    "POST /projects/{project_id}/milestones": P.RECORDS_EDIT,
    "PATCH /projects/{project_id}/milestones/{milestone_id}": P.RECORDS_EDIT,
    "GET /invoices": P.BILLING_VIEW,
    "POST /clients/{client_id}/invoices": P.BILLING_MANAGE,
    "PATCH /invoices/{invoice_id}": P.BILLING_MANAGE,
    "POST /invoices/{invoice_id}/payments": P.BILLING_MANAGE,
    "GET /support/tickets": P.VIEW,
    "POST /clients/{client_id}/tickets": P.RECORDS_EDIT,
    "POST /support/tickets/{ticket_id}/move": P.RECORDS_EDIT,
    "GET /support/renewals": P.VIEW,
    "POST /clients/{client_id}/renewals": P.RECORDS_EDIT,
    "PATCH /support/renewals/{renewal_id}": P.RECORDS_EDIT,
    "POST /clients/{client_id}/summary": P.RECORDS_EDIT,
    # Analytics (19A-19D) and monitoring (19E)
    "GET /analytics/campaigns": P.VIEW,
    "GET /analytics/quality": P.VIEW,
    "GET /analytics/costs": P.VIEW,
    "POST /analytics/costs/sync": P.SETTINGS_MANAGE,
    "POST /analytics/costs": P.SETTINGS_MANAGE,
    "GET /analytics/export": P.VIEW,
    "GET /settings/monitoring": P.SETTINGS_MANAGE,
    "GET /sms/templates": P.VIEW,
    "POST /sms/templates": P.OUTREACH_APPROVE,
    "PATCH /sms/templates/{template_id}": P.OUTREACH_APPROVE,
    "POST /communications/paste": P.OUTREACH_EDIT,
    "GET /communications/inbound": P.VIEW,
    "POST /communications/inbound/{row_id}/assign": P.OUTREACH_EDIT,
    "GET /calls": P.VIEW,
    "GET /calls/{call_id}": P.VIEW,
    "POST /organizations/{org_id}/calls": P.OUTREACH_APPROVE,
    "POST /calls/{call_id}/cancel": P.OUTREACH_APPROVE,
    "PUT /organizations/{org_id}/contacts/{contact_id}/dnd": P.RECORDS_EDIT,
    "POST /calls/simulate": P.OUTREACH_EDIT,
    "GET /tasks": P.VIEW,
    "POST /tasks/{task_id}/done": P.OUTREACH_EDIT,
    "POST /tasks/{task_id}/dismiss": P.OUTREACH_EDIT,
    # Interventions and notifications (notifications are the caller's own)
    "GET /interventions": P.VIEW,
    "GET /interventions/counts": P.VIEW,
    "GET /interventions/{intervention_id}": P.VIEW,
    "GET /interventions/{intervention_id}/packets": P.VIEW,
    "POST /interventions/{intervention_id}/packet": P.INTERVENTIONS_HANDLE,
    "POST /interventions/{intervention_id}/acknowledge": P.INTERVENTIONS_HANDLE,
    "POST /interventions/{intervention_id}/take-over": P.INTERVENTIONS_HANDLE,
    "POST /interventions/{intervention_id}/resolve": P.INTERVENTIONS_HANDLE,
    "POST /interventions/{intervention_id}/dismiss": P.INTERVENTIONS_HANDLE,
    "GET /notifications": P.VIEW,
    "POST /notifications/{notification_id}/read": P.VIEW,
    "POST /notifications/read-all": P.VIEW,
    "GET /notification-preferences": P.VIEW,
    "PUT /notification-preferences": P.VIEW,
    # Pipeline runs and agents
    "POST /organizations/{org_id}/pipeline": P.PIPELINE_RUN,
    "GET /pipeline/runs": P.VIEW,
    "GET /pipeline/runs/{run_id}": P.VIEW,
    "POST /pipeline/runs/{run_id}/resume": P.PIPELINE_RUN,
    "POST /pipeline/runs/{run_id}/retry": P.PIPELINE_RUN,
    "POST /pipeline/runs/{run_id}/pause": P.PIPELINE_RUN,
    "POST /pipeline/runs/{run_id}/cancel": P.PIPELINE_RUN,
    "GET /agents": P.VIEW,
    "PATCH /agents/{key}": P.SETTINGS_MANAGE,
    # Audit log (15B): owner only, read only
    "GET /audit-logs": P.AUDIT_VIEW,
    "GET /audit-logs/verify": P.AUDIT_VIEW,
}


def route_key(method: str, path: str) -> str:
    return f"{method.upper()} {path}"


def required_permission(request: Request) -> Permission | None:
    """The permission the matched route needs, or None if the route is not in the table."""
    route = request.scope.get("route")
    if not isinstance(route, APIRoute):
        return None
    method = "GET" if request.method == "HEAD" else request.method
    return ROUTES.get(route_key(method, route.path))


async def require_permission(request: Request, member: CurrentMember) -> None:
    """Router dependency: 403 unless the caller's role grants the matched route's permission."""
    needed = required_permission(request)
    if needed is None:
        raise AppError("forbidden", "This action is not permitted.", 403)
    if not has_permission(member.role, needed):
        raise AppError(
            "permission_denied",
            f"Your role ({member.role}) does not allow this action ({needed.value}).",
            403,
        )


Authorized = [Depends(require_permission)]
RequirePermission = Annotated[None, Depends(require_permission)]
