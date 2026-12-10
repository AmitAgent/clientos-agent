"""Import every model module here so Alembic autogenerate can see it."""

from app.models.job import Job
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember

__all__ = [
    "Job",
    "Organization",
    "OrganizationContact",
    "User",
    "Workspace",
    "WorkspaceMember",
]
