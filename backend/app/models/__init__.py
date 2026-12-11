"""Import every model module here so Alembic autogenerate can see it."""

from app.models.agent_execution import AgentExecution
from app.models.builder import (
    AutomationWorkflow,
    BuilderRun,
    GuardrailOverride,
    ImpactEstimate,
    OrganizationWorkflow,
    SoftwareBlueprint,
    SoftwareOpportunity,
    SolutionProposal,
    WorkflowInefficiency,
)
from app.models.discovery_run import DiscoveryRun
from app.models.fetched_page import FetchedPage
from app.models.job import Job
from app.models.knowledge_document import KnowledgeDocument
from app.models.lead import Lead, LeadActivity
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.organization_merge import OrganizationDomainAlias, OrganizationMerge
from app.models.organization_profile import OrganizationProfile
from app.models.organization_research import OrganizationResearch
from app.models.research_claim import ResearchClaim
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember

__all__ = [
    "AgentExecution",
    "AutomationWorkflow",
    "BuilderRun",
    "GuardrailOverride",
    "ImpactEstimate",
    "OrganizationWorkflow",
    "SoftwareBlueprint",
    "SoftwareOpportunity",
    "SolutionProposal",
    "WorkflowInefficiency",
    "DiscoveryRun",
    "FetchedPage",
    "Job",
    "KnowledgeDocument",
    "Lead",
    "LeadActivity",
    "Organization",
    "OrganizationContact",
    "OrganizationDomainAlias",
    "OrganizationMerge",
    "OrganizationProfile",
    "OrganizationResearch",
    "ResearchClaim",
    "User",
    "Workspace",
    "WorkspaceMember",
]
