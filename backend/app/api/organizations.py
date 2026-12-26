"""Organization and contact API (2B). Every query is scoped to the caller's workspace."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.events import ORGANIZATION_CREATED, ORGANIZATION_UPDATED, dispatcher
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.organization import Organization
from app.models.organization_contact import ContactVerification, OrganizationContact
from app.schemas.duplicates import (
    DuplicateCandidateRead,
    DuplicateCheckRequest,
    DuplicateReasonRead,
    DuplicateResult,
    OrganizationCreated,
)
from app.schemas.organization import (
    ContactCreate,
    ContactRead,
    ContactUpdate,
    OrganizationCreate,
    OrganizationPage,
    OrganizationRead,
    OrganizationUpdate,
)
from app.schemas.visit_brief import VisitBrief
from app.services import research_contacts, visit_brief
from app.services.duplicates import DuplicateConfig, Match, Probe, find_duplicates
from app.services.email_validation import validate_contact
from app.services.merge import domain_alias_owner, has_active_merges
from app.services.normalization import (
    normalize_email,
    normalize_name,
    normalize_phone,
    normalize_website,
)
from app.services.products import INSTITUTE_OS, get_product
from app.services.student_strength import MAX_STUDENTS, check_strength
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/organizations", tags=["organizations"], dependencies=Authorized)

DOMAIN_INDEX = "uq_organizations_workspace_id_normalized_domain"
STRENGTH_FIELDS = (
    "student_strength",
    "student_strength_source",
    "student_strength_verified_at",
)
SORT_COLUMNS: dict[str, Any] = {
    "name": Organization.normalized_name,
    "city": Organization.city,
    "created_at": Organization.created_at,
    "updated_at": Organization.updated_at,
}

Session = Annotated[AsyncSession, Depends(get_session)]


def get_phone_region(request: Request) -> str:
    return str(request.app.state.settings.default_phone_region)


PhoneRegion = Annotated[str, Depends(get_phone_region)]


def get_duplicate_config(request: Request) -> DuplicateConfig:
    return DuplicateConfig.from_settings(request.app.state.settings)


DuplicateSettings = Annotated[DuplicateConfig, Depends(get_duplicate_config)]


def _invalid(message: str) -> AppError:
    return AppError("validation_error", message, 422)


def _like_pattern(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _organization_columns(data: dict[str, Any], region: str) -> dict[str, Any]:
    """Map validated input fields to model columns, normalizing name, website and phone."""
    columns = dict(data)
    try:
        if "name" in columns:
            columns["normalized_name"] = normalize_name(columns["name"])
        if "website" in columns:
            if columns["website"] is None:
                columns["normalized_domain"] = None
            else:
                site, domain = normalize_website(columns["website"])
                columns["website"], columns["normalized_domain"] = site, domain
        if "phone" in columns:
            phone = columns.pop("phone")
            columns["phone_e164"] = None if phone is None else normalize_phone(phone, region)
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    return columns


def _check_strength(columns: dict[str, Any], org: Organization | None = None) -> None:
    """The strength fields must make sense together after this change is applied."""
    if org is not None and not any(field in columns for field in STRENGTH_FIELDS):
        return
    strength, source, verified_at = (
        columns.get(field, getattr(org, field, None)) for field in STRENGTH_FIELDS
    )
    try:
        check_strength(strength, source, verified_at)
    except ValueError as exc:
        raise _invalid(str(exc)) from exc


def _contact_columns(data: dict[str, Any], region: str) -> dict[str, Any]:
    columns = dict(data)
    try:
        if columns.get("email") is not None:
            columns["email"] = normalize_email(columns["email"])
        if columns.get("phone") is not None:
            columns["phone"] = normalize_phone(columns["phone"], region)
    except ValueError as exc:
        raise _invalid(str(exc)) from exc
    return columns


def _apply(instance: Any, columns: dict[str, Any]) -> list[str]:
    """Set only the columns whose value changed. Returns the sorted names that changed."""
    changed = []
    for key, value in columns.items():
        if getattr(instance, key) != value:
            setattr(instance, key, value)
            changed.append(key)
    return sorted(changed)


async def _commit(session: AsyncSession) -> None:
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if DOMAIN_INDEX in str(exc.orig):
            raise AppError(
                "duplicate_domain",
                "An organization with this website domain already exists in this workspace.",
                409,
            ) from exc
        raise


async def _get_organization(
    session: AsyncSession, org_id: uuid.UUID, workspace_id: uuid.UUID
) -> Organization:
    org = await get_scoped(session, Organization, org_id, workspace_id)
    if org is None:
        raise AppError("not_found", "Organization not found.", 404)
    return org


async def _get_active_organization(
    session: AsyncSession, org_id: uuid.UUID, workspace_id: uuid.UUID
) -> Organization:
    """Like _get_organization, but a merged organization is read-only (409)."""
    org = await _get_organization(session, org_id, workspace_id)
    if org.merged_into_id is not None:
        raise AppError(
            "organization_merged",
            "This organization was merged into another one and can no longer be changed.",
            409,
        )
    return org


async def _ensure_domain_free(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    columns: dict[str, Any],
    org_id: uuid.UUID | None = None,
) -> None:
    """A domain inherited by another organization through a merge counts as taken (2G)."""
    domain = columns.get("normalized_domain")
    if not domain:
        return
    owner = await domain_alias_owner(session, workspace_id, domain)
    if owner is not None and owner != org_id:
        raise AppError(
            "duplicate_domain",
            "An organization with this website domain already exists in this workspace.",
            409,
        )


async def _get_contact(
    session: AsyncSession, org: Organization, contact_id: uuid.UUID
) -> OrganizationContact:
    contact = await get_scoped(session, OrganizationContact, contact_id, org.workspace_id)
    if contact is None or contact.organization_id != org.id:
        raise AppError("not_found", "Contact not found.", 404)
    return contact


async def _candidates(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    probe: Probe,
    config: DuplicateConfig,
) -> list[DuplicateCandidateRead]:
    matches = await find_duplicates(session, workspace_id, probe, config)
    return await _to_candidates(session, workspace_id, matches)


async def _to_candidates(
    session: AsyncSession, workspace_id: uuid.UUID, matches: list[Match]
) -> list[DuplicateCandidateRead]:
    if not matches:
        return []
    rows = await session.scalars(
        scoped_select(Organization, workspace_id).where(
            Organization.id.in_([m.organization_id for m in matches])
        )
    )
    by_id = {org.id: org for org in rows}
    return [
        DuplicateCandidateRead(
            organization=OrganizationRead.model_validate(by_id[m.organization_id]),
            score=m.score,
            reasons=[DuplicateReasonRead(code=r.code, message=r.message) for r in m.reasons],
        )
        for m in matches
        if m.organization_id in by_id
    ]


async def _publish_updated(org: Organization, changed: list[str]) -> None:
    await dispatcher.publish(
        ORGANIZATION_UPDATED,
        {
            "organization_id": str(org.id),
            "workspace_id": str(org.workspace_id),
            "changed": changed,
        },
    )


@router.post("", response_model=OrganizationCreated, status_code=201)
async def create_organization(
    body: OrganizationCreate,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
    duplicate_config: DuplicateSettings,
) -> OrganizationCreated:
    columns = _organization_columns(body.model_dump(), region)
    _check_strength(columns)
    await _ensure_domain_free(session, workspace.id, columns)
    org = Organization(workspace_id=workspace.id, **columns)
    session.add(org)
    await _commit(session)
    await session.refresh(org)
    await dispatcher.publish(
        ORGANIZATION_CREATED,
        {"organization_id": str(org.id), "workspace_id": str(workspace.id)},
    )
    duplicates: list[DuplicateCandidateRead] = []
    try:
        duplicates = await _candidates(
            session, workspace.id, Probe.from_organization(org), duplicate_config
        )
    except Exception:  # the organization is saved; a warning must never turn that into an error
        logger.exception("duplicate check failed for organization %s", org.id)
    return OrganizationCreated(
        **OrganizationRead.model_validate(org).model_dump(), duplicates=duplicates
    )


@router.post("/check-duplicates", response_model=DuplicateResult)
async def check_duplicates(
    body: DuplicateCheckRequest,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
    duplicate_config: DuplicateSettings,
) -> DuplicateResult:
    """Check data that is not saved yet, for example while the create form is being filled in."""
    columns = _organization_columns(
        {"name": body.name, "website": body.website, "phone": body.phone}, region
    )
    probe = Probe(
        normalized_name=columns["normalized_name"],
        city=body.city,
        domain=columns.get("normalized_domain"),
        phone_e164=columns.get("phone_e164"),
        exclude_id=body.exclude_id,
    )
    return DuplicateResult(
        duplicates=await _candidates(session, workspace.id, probe, duplicate_config)
    )


@router.get("", response_model=OrganizationPage)
async def list_organizations(
    workspace: CurrentWorkspace,
    session: Session,
    q: Annotated[str | None, Query(max_length=200)] = None,
    state: Annotated[str | None, Query(max_length=100)] = None,
    industry: Annotated[str | None, Query(max_length=100)] = None,
    source: Annotated[str | None, Query(max_length=50)] = None,
    strength_known: bool | None = None,
    min_students: Annotated[int | None, Query(ge=1, le=MAX_STUDENTS)] = None,
    max_students: Annotated[int | None, Query(ge=1, le=MAX_STUDENTS)] = None,
    include_archived: bool = False,
    include_merged: bool = False,
    sort: Literal["name", "city", "created_at", "updated_at"] = "name",
    order: Literal["asc", "desc"] = "asc",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrganizationPage:
    statement = scoped_select(Organization, workspace.id)
    if not include_archived:
        statement = statement.where(Organization.archived_at.is_(None))
    if not include_merged:
        statement = statement.where(Organization.merged_into_id.is_(None))
    for column, value in (
        (Organization.state, state),
        (Organization.industry, industry),
        (Organization.source, source),
    ):
        if value and value.strip():
            statement = statement.where(func.lower(column) == value.strip().lower())
    # Unknown strength never matches a range: an empty value is not a small one.
    if strength_known is not None:
        known = Organization.student_strength.is_not(None)
        statement = statement.where(known if strength_known else ~known)
    if min_students is not None:
        statement = statement.where(Organization.student_strength >= min_students)
    if max_students is not None:
        statement = statement.where(Organization.student_strength <= max_students)
    needle = (q or "").strip()
    if needle:
        clauses = [
            Organization.name.ilike(_like_pattern(needle), escape="\\"),
            Organization.normalized_domain.ilike(_like_pattern(needle), escape="\\"),
        ]
        try:
            clauses.append(
                Organization.normalized_name.like(
                    _like_pattern(normalize_name(needle)), escape="\\"
                )
            )
        except ValueError:
            pass
        statement = statement.where(or_(*clauses))

    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    sort_column = SORT_COLUMNS[sort]
    ordering = sort_column.desc() if order == "desc" else sort_column.asc()
    rows = (
        await session.scalars(
            statement.order_by(ordering, Organization.id).limit(limit).offset(offset)
        )
    ).all()
    return OrganizationPage(
        items=[OrganizationRead.model_validate(row) for row in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.get("/{org_id}", response_model=OrganizationRead)
async def read_organization(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> OrganizationRead:
    return OrganizationRead.model_validate(await _get_organization(session, org_id, workspace.id))


@router.get("/{org_id}/duplicates", response_model=DuplicateResult)
async def read_duplicates(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    duplicate_config: DuplicateSettings,
) -> DuplicateResult:
    org = await _get_organization(session, org_id, workspace.id)
    if org.merged_into_id is not None:
        return DuplicateResult(duplicates=[])
    return DuplicateResult(
        duplicates=await _candidates(
            session, workspace.id, Probe.from_organization(org), duplicate_config
        )
    )


@router.get("/{org_id}/visit-brief", response_model=VisitBrief)
async def read_visit_brief(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    product: Annotated[str, Query(max_length=50)] = INSTITUTE_OS.key,
) -> VisitBrief:
    """What to know, ask and not promise when visiting this organization about a product."""
    org = await _get_organization(session, org_id, workspace.id)
    return await visit_brief.build(session, org, get_product(product))


@router.patch("/{org_id}", response_model=OrganizationRead)
async def update_organization(
    org_id: uuid.UUID,
    body: OrganizationUpdate,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
) -> OrganizationRead:
    org = await _get_active_organization(session, org_id, workspace.id)
    columns = _organization_columns(body.model_dump(exclude_unset=True), region)
    _check_strength(columns, org)
    await _ensure_domain_free(session, workspace.id, columns, org.id)
    changed = _apply(org, columns)
    if changed:
        await _commit(session)
        await session.refresh(org)
        await _publish_updated(org, changed)
    return OrganizationRead.model_validate(org)


@router.post("/{org_id}/archive", response_model=OrganizationRead)
async def archive_organization(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> OrganizationRead:
    org = await _get_active_organization(session, org_id, workspace.id)
    if org.archived_at is None:
        org.archived_at = datetime.now(UTC)
        await _commit(session)
        await session.refresh(org)
        await _publish_updated(org, ["archived_at"])
    return OrganizationRead.model_validate(org)


@router.post("/{org_id}/unarchive", response_model=OrganizationRead)
async def unarchive_organization(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> OrganizationRead:
    org = await _get_active_organization(session, org_id, workspace.id)
    if org.archived_at is not None:
        org.archived_at = None
        await _commit(session)
        await session.refresh(org)
        await _publish_updated(org, ["archived_at"])
    return OrganizationRead.model_validate(org)


@router.delete("/{org_id}", status_code=204, response_class=Response)
async def delete_organization(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> Response:
    org = await _get_active_organization(session, org_id, workspace.id)
    if await has_active_merges(session, org.id):
        raise AppError(
            "has_merges",
            "Other organizations were merged into this one. "
            "Undo those merges first, or archive it.",
            409,
        )
    await session.delete(org)
    await session.commit()
    return Response(status_code=204)


@router.get("/{org_id}/contacts", response_model=list[ContactRead])
async def list_contacts(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[ContactRead]:
    org = await _get_organization(session, org_id, workspace.id)
    rows = (
        await session.scalars(
            scoped_select(OrganizationContact, workspace.id)
            .where(OrganizationContact.organization_id == org.id)
            .order_by(OrganizationContact.created_at, OrganizationContact.id)
        )
    ).all()
    return [ContactRead.model_validate(row) for row in rows]


@router.post("/{org_id}/contacts", response_model=ContactRead, status_code=201)
async def create_contact(
    org_id: uuid.UUID,
    body: ContactCreate,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
) -> ContactRead:
    org = await _get_active_organization(session, org_id, workspace.id)
    columns = _contact_columns(body.model_dump(), region)
    contact = OrganizationContact(workspace_id=workspace.id, organization_id=org.id, **columns)
    if contact.email:
        await validate_contact(contact, get_settings())  # 9C
    session.add(contact)
    await session.commit()
    await session.refresh(contact)
    return ContactRead.model_validate(contact)


@router.get("/{org_id}/contacts/{contact_id}", response_model=ContactRead)
async def read_contact(
    org_id: uuid.UUID, contact_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ContactRead:
    org = await _get_organization(session, org_id, workspace.id)
    return ContactRead.model_validate(await _get_contact(session, org, contact_id))


@router.patch("/{org_id}/contacts/{contact_id}", response_model=ContactRead)
async def update_contact(
    org_id: uuid.UUID,
    contact_id: uuid.UUID,
    body: ContactUpdate,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
) -> ContactRead:
    org = await _get_active_organization(session, org_id, workspace.id)
    contact = await _get_contact(session, org, contact_id)
    if contact.erased_at is not None:
        raise AppError("contact_erased", "This contact's personal data was erased.", 409)
    values = body.model_dump(exclude_unset=True)
    verified = values.pop("verified", None)
    columns = _contact_columns(values, region)
    merged = {f: columns.get(f, getattr(contact, f)) for f in ("name", "email", "phone")}
    if not any(merged.values()):
        raise _invalid("A contact needs at least a name, email or phone.")
    before = {"email": contact.email, "phone": contact.phone}
    changed = _apply(contact, columns)
    replaced = [f for f in before if f in changed]
    if replaced and contact.source == research_contacts.SOURCE:
        await research_contacts.dismiss(session, org, *(before[f] for f in replaced))
    if any(before[f] for f in replaced):  # the source and the check were for the old value
        contact.source_url = contact.verification_note = contact.verified_at = None
        contact.verification_status = ContactVerification.NOT_CHECKED.value
    if verified:
        contact.verification_status = ContactVerification.VERIFIED.value
        contact.verified_at = datetime.now(UTC)
        contact.verification_note = None
        if contact.source_url:
            contact.is_publicly_listed = True
        changed.append("verified")
    if "email" in changed:
        await validate_contact(contact, get_settings())  # 9C
    if changed:
        await session.commit()
        await session.refresh(contact)
    return ContactRead.model_validate(contact)


@router.post("/{org_id}/contacts/{contact_id}/validate-email", response_model=ContactRead)
async def revalidate_email(
    org_id: uuid.UUID, contact_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ContactRead:
    """Check the contact's email again: syntax, disposable domain, MX (9C)."""
    org = await _get_organization(session, org_id, workspace.id)
    contact = await _get_contact(session, org, contact_id)
    if not contact.email:
        raise _invalid("This contact has no email address.")
    await validate_contact(contact, get_settings())
    await session.commit()
    await session.refresh(contact)
    return ContactRead.model_validate(contact)


@router.delete("/{org_id}/contacts/{contact_id}", status_code=204, response_class=Response)
async def delete_contact(
    org_id: uuid.UUID, contact_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> Response:
    org = await _get_active_organization(session, org_id, workspace.id)
    contact = await _get_contact(session, org, contact_id)
    if contact.source == research_contacts.SOURCE:
        await research_contacts.dismiss(session, org, contact.email, contact.phone)
    await session.delete(contact)
    await session.commit()
    return Response(status_code=204)
