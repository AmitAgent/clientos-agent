"""FastAPI application factory.

Run with:  uvicorn app.main:create_app --factory --reload
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import health
from app.api.agent_executions import router as agent_executions_router
from app.api.agents import router as agents_router
from app.api.auth import router as auth_router
from app.api.builder import router as builder_router
from app.api.campaigns import router as campaigns_router
from app.api.claims import router as claims_router
from app.api.communications import router as communications_router
from app.api.conversations import router as conversations_router
from app.api.deliverability import router as deliverability_router
from app.api.discovery import router as discovery_router
from app.api.drafts import router as drafts_router
from app.api.health_db import router as health_db_router
from app.api.imports import router as imports_router
from app.api.industry_packs import router as industry_packs_router
from app.api.interventions import router as interventions_router
from app.api.jobs import router as jobs_router
from app.api.knowledge import router as knowledge_router
from app.api.leads import org_router as lead_org_router
from app.api.leads import router as leads_router
from app.api.merges import router as merges_router
from app.api.organizations import router as organizations_router
from app.api.overview import router as overview_router
from app.api.pipeline import router as pipeline_router
from app.api.proposals import router as proposals_router
from app.api.public_unsubscribe import router as public_unsubscribe_router
from app.api.research import router as research_router
from app.api.settings import router as settings_router
from app.api.suppressions import router as suppressions_router
from app.api.tasks import router as tasks_router
from app.api.webhooks.email import router as email_webhook_router
from app.api.webhooks.whatsapp import router as whatsapp_webhook_router
from app.api.whatsapp import router as whatsapp_router
from app.api.workflows import router as workflows_router
from app.api.workspaces import router as workspaces_router
from app.api.ws import router as ws_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.limits import BodySizeLimit, LoginLimiter
from app.core.logging import configure_logging
from app.services.identity_resolution import register_conversation_hooks
from app.services.leads import register_lead_hooks
from app.services.realtime import register_realtime_hooks


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_json)

    app = FastAPI(title="ClientOS AI", version=__version__)
    app.state.settings = settings

    app.state.login_limiter = LoginLimiter(
        settings.login_max_attempts, settings.login_window_seconds
    )
    app.add_middleware(BodySizeLimit, max_bytes=settings.max_request_bytes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Accept", "X-Workspace-Id"],
        max_age=600,
    )
    register_exception_handlers(app)
    app.include_router(health.router)
    app.include_router(health_db_router)
    app.include_router(auth_router)
    app.include_router(workspaces_router)
    app.include_router(jobs_router)
    app.include_router(merges_router)
    app.include_router(organizations_router)
    app.include_router(imports_router)
    app.include_router(discovery_router)
    app.include_router(agent_executions_router)
    app.include_router(claims_router)
    app.include_router(research_router)
    app.include_router(knowledge_router)
    app.include_router(industry_packs_router)
    app.include_router(workflows_router)
    app.include_router(builder_router)
    app.include_router(proposals_router)
    app.include_router(leads_router)
    app.include_router(lead_org_router)
    app.include_router(suppressions_router)
    app.include_router(communications_router)
    app.include_router(campaigns_router)
    app.include_router(drafts_router)
    app.include_router(public_unsubscribe_router)
    app.include_router(email_webhook_router)
    app.include_router(settings_router)
    app.include_router(deliverability_router)
    app.include_router(whatsapp_router)
    app.include_router(whatsapp_webhook_router)
    app.include_router(tasks_router)
    app.include_router(conversations_router)
    app.include_router(interventions_router)
    app.include_router(pipeline_router)
    app.include_router(overview_router)
    app.include_router(agents_router)
    app.include_router(ws_router)
    register_lead_hooks()
    register_conversation_hooks()
    register_realtime_hooks()
    return app
