"""Import every model module here so Alembic autogenerate can see it."""

from app.models.agent_configuration import AgentConfiguration
from app.models.agent_execution import AgentExecution
from app.models.assisted_task import AssistedTask
from app.models.audit_log import AuditLog
from app.models.billing import Invoice, Payment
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
from app.models.call import Call
from app.models.campaign import Campaign, CampaignTarget
from app.models.client import Client, ClientContact, ClientRelationshipEntry
from app.models.client_feedback import ClientFeedback
from app.models.client_onboarding import ClientOnboarding
from app.models.communication import CommunicationChannel, CommunicationLog, ConversationSession
from app.models.conversation import MessageClassification
from app.models.cost_entry import CostEntry
from app.models.demo import Demo
from app.models.discovery_run import DiscoveryRun
from app.models.email import EmailEvent, UnmatchedEmail
from app.models.fetched_page import FetchedPage
from app.models.intervention import HandoverPacket, HumanIntervention
from app.models.job import Job
from app.models.knowledge_document import KnowledgeDocument
from app.models.lead import Lead, LeadActivity
from app.models.message_draft import MessageDraft, SendDecision
from app.models.notification import Notification, NotificationPreference
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.organization_merge import OrganizationDomainAlias, OrganizationMerge
from app.models.organization_profile import OrganizationProfile
from app.models.organization_research import OrganizationResearch
from app.models.pipeline_run import PipelineRun
from app.models.project import Project, ProjectMilestone, ProjectRequirement
from app.models.research_claim import ResearchClaim
from app.models.sms_template import SmsTemplate
from app.models.support_ticket import ServiceRenewal, SupportTicket
from app.models.suppression_record import SuppressionRecord
from app.models.unmatched_inbound import UnmatchedInbound
from app.models.user import User
from app.models.whatsapp import UnmatchedWhatsApp, WhatsAppTemplate
from app.models.workspace import Workspace, WorkspaceMember
from app.models.workspace_settings import WorkspaceSettings

__all__ = [
    "Client",
    "ClientContact",
    "ClientFeedback",
    "ClientOnboarding",
    "ClientRelationshipEntry",
    "CostEntry",
    "Invoice",
    "Payment",
    "Project",
    "ProjectMilestone",
    "ProjectRequirement",
    "ServiceRenewal",
    "SupportTicket",
    "AgentConfiguration",
    "AssistedTask",
    "AuditLog",
    "UnmatchedWhatsApp",
    "WhatsAppTemplate",
    "Campaign",
    "CampaignTarget",
    "CommunicationChannel",
    "CommunicationLog",
    "ConversationSession",
    "MessageDraft",
    "SendDecision",
    "SmsTemplate",
    "SuppressionRecord",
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
    "Call",
    "Demo",
    "DiscoveryRun",
    "HandoverPacket",
    "HumanIntervention",
    "Notification",
    "NotificationPreference",
    "MessageClassification",
    "EmailEvent",
    "UnmatchedEmail",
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
    "PipelineRun",
    "ResearchClaim",
    "UnmatchedInbound",
    "User",
    "Workspace",
    "WorkspaceMember",
    "WorkspaceSettings",
]
