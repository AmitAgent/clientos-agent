"""Duplicate merge workflow (2G). Merging is always a deliberate user action, never automatic.

A merge keeps the *winner* and soft-deletes the *loser*: the loser row stays, read-only, with
``merged_into_id`` pointing at the winner. Everything that belongs to the loser is re-pointed at the
winner by a **merge handler**, one per table that references organizations. Each handler returns
JSON undo data, stored on the ``organization_merges`` row, so a merge can be reverted from its
record alone.

Adding a table with an ``organization_id`` (or any foreign key to ``organizations``)? Register a
handler for it with :func:`register_merge_handler` in a module that ``app.main`` imports.
``tests/db/test_merge_registry.py`` fails until you do.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol

from sqlalchemy import MetaData, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.organization_merge import OrganizationDomainAlias, OrganizationMerge
from app.services.tenancy import get_scoped, scoped_select

Side = Literal["winner", "loser"]

# Organization fields the user can pick per side. Derived columns travel with their field.
MERGEABLE_FIELDS: tuple[str, ...] = (
    "name",
    "industry",
    "website",
    "phone_e164",
    "country",
    "state",
    "city",
    "address",
    "notes",
    "student_strength",
)
FIELD_COLUMNS: dict[str, tuple[str, ...]] = {
    "name": ("name", "normalized_name"),
    "website": ("website", "normalized_domain"),
    "student_strength": (
        "student_strength",
        "student_strength_source",
        "student_strength_verified_at",
    ),
}
DATE_COLUMNS = frozenset({"student_strength_verified_at"})

# Tables that reference organizations but are part of the merge machinery itself.
EXEMPT_TABLES = frozenset({"organizations", "organization_merges"})


@dataclass
class MergeContext:
    session: AsyncSession
    workspace_id: uuid.UUID
    winner: Organization
    loser: Organization
    merge: OrganizationMerge
    # The winner's domain before the merge changed any field.
    previous_winner_domain: str | None = None
    conflicts: list[str] = field(default_factory=list)


class MergeHandler(Protocol):
    """Re-points one table's rows from the loser to the winner, and back on revert."""

    table: str

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        """Move the loser's rows. Return JSON-serializable undo data."""
        ...

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        """Undo ``merge`` using its data. Append to ``ctx.conflicts`` for anything left as is."""
        ...


_HANDLERS: dict[str, MergeHandler] = {}


def register_merge_handler(handler: MergeHandler) -> MergeHandler:
    existing = _HANDLERS.get(handler.table)
    if existing is not None and existing is not handler:
        raise ValueError(f"a merge handler for {handler.table} is already registered")
    _HANDLERS[handler.table] = handler
    return handler


class MoveRowsMergeHandler:
    """The loser's rows of one table (by ``organization_id``) move to the winner, and back on
    revert. For tables with no rule beyond "the rows follow the organization"."""

    def __init__(self, model: Any) -> None:
        self.model = model
        self.table = model.__tablename__

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        rows = await ctx.session.scalars(
            scoped_select(self.model, ctx.workspace_id).where(
                self.model.organization_id == ctx.loser.id
            )
        )
        moved = []
        for row in rows:
            row.organization_id = ctx.winner.id
            moved.append(str(row.id))
        await ctx.session.flush()
        return {"moved": moved}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        for row_id in data.get("moved", []):
            row = await get_scoped(ctx.session, self.model, uuid.UUID(row_id), ctx.workspace_id)
            if row is not None and row.organization_id == ctx.winner.id:
                row.organization_id = ctx.loser.id
        await ctx.session.flush()


def merge_handlers() -> dict[str, MergeHandler]:
    return dict(_HANDLERS)


def tables_needing_handlers(metadata: MetaData) -> set[str]:
    """Tables with an ``organization_id`` column or a foreign key to ``organizations``."""
    tables = set()
    for table in metadata.tables.values():
        references = any(
            fk.target_fullname.startswith("organizations.") for fk in table.foreign_keys
        )
        if references or "organization_id" in table.columns:
            tables.add(table.name)
    return tables - EXEMPT_TABLES


def unregistered_tables(metadata: MetaData) -> list[str]:
    return sorted(tables_needing_handlers(metadata) - _HANDLERS.keys())


# --- Contacts -------------------------------------------------------------------------------

CONTACT_FILL_FIELDS = ("name", "role", "email", "phone")
CONTACT_FLAG_FIELDS = ("is_publicly_listed", "is_decision_maker")
CONTACT_SNAPSHOT_FIELDS = (
    "id",
    "name",
    "role",
    "email",
    "phone",
    "source",
    "source_url",
    "verification_status",
    "verification_note",
    "is_publicly_listed",
    "is_decision_maker",
    "email_validity",
    "consent_basis",
    "email_opt_in",
    "whatsapp_opt_in",
    "sms_opt_in",
    "voice_opt_in",
    "created_at",
)


def _fold(value: str | None) -> str | None:
    if value is None:
        return None
    folded = " ".join(value.casefold().split())
    return folded or None


def same_contact(a: OrganizationContact, b: OrganizationContact) -> bool:
    """Whether two contacts are the same person. The strongest identifier both have decides."""
    if a.email and b.email:
        return _fold(a.email) == _fold(b.email)
    if a.phone and b.phone:
        return a.phone == b.phone
    name_a, name_b = _fold(a.name), _fold(b.name)
    return name_a is not None and name_a == name_b


def _contact_snapshot(contact: OrganizationContact) -> dict[str, Any]:
    data = {name: getattr(contact, name) for name in CONTACT_SNAPSHOT_FIELDS}
    data["id"] = str(contact.id)
    for name in ("created_at", "verified_at"):
        value = getattr(contact, name)
        data[name] = value.isoformat() if value else None
    return data


def _contact_from_snapshot(
    data: dict[str, Any], workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> OrganizationContact:
    values = dict(data)
    values["id"] = uuid.UUID(values["id"])
    created = values.pop("created_at", None)
    if values.get("verified_at"):
        values["verified_at"] = datetime.fromisoformat(values["verified_at"])
    contact = OrganizationContact(
        workspace_id=workspace_id, organization_id=organization_id, **values
    )
    if created:
        contact.created_at = datetime.fromisoformat(created)
    return contact


class ContactsMergeHandler:
    """Moves the loser's contacts to the winner. A contact that is the same person as one the
    winner already has is combined into it: blank fields are filled and the duplicate removed."""

    table = "organization_contacts"

    async def _contacts(self, ctx: MergeContext, org_id: uuid.UUID) -> list[OrganizationContact]:
        rows = await ctx.session.scalars(
            scoped_select(OrganizationContact, ctx.workspace_id)
            .where(OrganizationContact.organization_id == org_id)
            .order_by(OrganizationContact.created_at, OrganizationContact.id)
        )
        return list(rows)

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        kept = await self._contacts(ctx, ctx.winner.id)
        moved: list[str] = []
        combined: list[dict[str, Any]] = []
        for contact in await self._contacts(ctx, ctx.loser.id):
            target = next((c for c in kept if same_contact(c, contact)), None)
            if target is None:
                contact.organization_id = ctx.winner.id
                moved.append(str(contact.id))
                kept.append(contact)
                continue
            before: dict[str, Any] = {}
            after: dict[str, Any] = {}
            for name in CONTACT_FILL_FIELDS:
                value = getattr(contact, name)
                if getattr(target, name) is None and value is not None:
                    before[name], after[name] = None, value
                    setattr(target, name, value)
            for name in CONTACT_FLAG_FIELDS:
                if getattr(contact, name) and not getattr(target, name):
                    before[name], after[name] = False, True
                    setattr(target, name, True)
            combined.append(
                {
                    "kept": str(target.id),
                    "removed": _contact_snapshot(contact),
                    "before": before,
                    "after": after,
                }
            )
            await ctx.session.delete(contact)
        await ctx.session.flush()
        return {"moved": moved, "combined": combined}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        session = ctx.session
        for item in reversed(data.get("combined", [])):
            target = await get_scoped(
                session, OrganizationContact, uuid.UUID(item["kept"]), ctx.workspace_id
            )
            if target is not None:
                for name, after in item["after"].items():
                    if getattr(target, name) == after:
                        setattr(target, name, item["before"][name])
                    else:
                        ctx.conflicts.append(
                            f"Contact {target.name or target.email or target.id}: {name} was "
                            "changed after the merge and was left as is."
                        )
            removed = item["removed"]
            if await session.get(OrganizationContact, uuid.UUID(removed["id"])) is None:
                session.add(_contact_from_snapshot(removed, ctx.workspace_id, ctx.loser.id))
        for contact_id in data.get("moved", []):
            contact = await get_scoped(
                session, OrganizationContact, uuid.UUID(contact_id), ctx.workspace_id
            )
            if contact is None:
                ctx.conflicts.append(f"A moved contact ({contact_id}) was deleted after the merge.")
            elif contact.organization_id == ctx.winner.id:
                contact.organization_id = ctx.loser.id
        await session.flush()


# --- Domain aliases --------------------------------------------------------------------------


class DomainAliasesMergeHandler:
    """The winner inherits the loser's domain, and the loser's aliases, as aliases. If the winner
    took the loser's website, its own previous domain becomes an alias too."""

    table = "organization_domain_aliases"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        session = ctx.session
        rows = await session.scalars(
            scoped_select(OrganizationDomainAlias, ctx.workspace_id).where(
                OrganizationDomainAlias.organization_id == ctx.loser.id
            )
        )
        moved = []
        for alias in rows:
            alias.organization_id = ctx.winner.id
            moved.append(str(alias.id))

        primary = ctx.winner.normalized_domain
        wanted = [ctx.loser.normalized_domain, ctx.previous_winner_domain]
        added: list[str] = []
        for domain in wanted:
            if not domain or domain == primary or domain in added:
                continue
            taken = await session.scalar(
                scoped_select(OrganizationDomainAlias, ctx.workspace_id).where(
                    OrganizationDomainAlias.domain == domain
                )
            )
            if taken is None:
                session.add(
                    OrganizationDomainAlias(
                        workspace_id=ctx.workspace_id,
                        organization_id=ctx.winner.id,
                        domain=domain,
                        merge_id=ctx.merge.id,
                    )
                )
                added.append(domain)
        await session.flush()
        return {"moved": moved, "added": added}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        session = ctx.session
        rows = await session.scalars(
            scoped_select(OrganizationDomainAlias, ctx.workspace_id).where(
                OrganizationDomainAlias.merge_id == ctx.merge.id
            )
        )
        for alias in rows:
            await session.delete(alias)
        for alias_id in data.get("moved", []):
            alias = await get_scoped(
                session, OrganizationDomainAlias, uuid.UUID(alias_id), ctx.workspace_id
            )
            if alias is not None and alias.organization_id == ctx.winner.id:
                alias.organization_id = ctx.loser.id
        await session.flush()


register_merge_handler(ContactsMergeHandler())
register_merge_handler(DomainAliasesMergeHandler())


# --- Merge and revert ------------------------------------------------------------------------


def _merged_error() -> AppError:
    return AppError("organization_merged", "This organization was merged into another one.", 409)


async def _lock_pair(
    session: AsyncSession, workspace_id: uuid.UUID, first: uuid.UUID, second: uuid.UUID
) -> dict[uuid.UUID, Organization]:
    """Load both organizations FOR UPDATE, in id order so concurrent merges cannot deadlock."""
    rows = await session.scalars(
        scoped_select(Organization, workspace_id)
        .where(Organization.id.in_([first, second]))
        .order_by(Organization.id)
        .with_for_update()
    )
    return {org.id: org for org in rows}


def _to_json(value: Any) -> Any:
    return value.isoformat() if isinstance(value, date) else value


def _from_json(column: str, value: Any) -> Any:
    return date.fromisoformat(value) if value and column in DATE_COLUMNS else value


def default_side(winner: Organization, loser: Organization, name: str) -> Side:
    """Keep the winner's value unless it is blank and the loser has one."""
    if getattr(winner, name) is None and getattr(loser, name) is not None:
        return "loser"
    return "winner"


async def merge_organizations(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    winner_id: uuid.UUID,
    loser_id: uuid.UUID,
    choices: dict[str, Side],
    user_id: uuid.UUID | None,
) -> OrganizationMerge:
    """Merge ``loser`` into ``winner``. Flushes but does not commit."""
    if winner_id == loser_id:
        raise AppError("validation_error", "An organization cannot be merged into itself.", 422)
    orgs = await _lock_pair(session, workspace_id, winner_id, loser_id)
    winner, loser = orgs.get(winner_id), orgs.get(loser_id)
    if winner is None or loser is None:
        raise AppError("not_found", "Organization not found.", 404)
    if winner.merged_into_id is not None or loser.merged_into_id is not None:
        raise _merged_error()

    field_choices: dict[str, Any] = {}
    before: dict[str, dict[str, Any]] = {}
    after: dict[str, dict[str, Any]] = {}
    updates: dict[str, Any] = {}
    for name in MERGEABLE_FIELDS:
        side = choices.get(name) or default_side(winner, loser, name)
        if side != "loser":
            continue
        columns = FIELD_COLUMNS.get(name, (name,))
        if all(getattr(winner, c) == getattr(loser, c) for c in columns):
            continue
        field_choices[name] = "loser"
        before[name] = {c: _to_json(getattr(winner, c)) for c in columns}
        after[name] = {c: _to_json(getattr(loser, c)) for c in columns}
        updates.update({c: getattr(loser, c) for c in columns})

    previous_domain = winner.normalized_domain
    # Retire the loser first so its domain leaves the unique index before the winner may take it.
    loser.merged_into_id = winner.id
    loser.merged_at = datetime.now(UTC)
    await session.flush()
    for column, value in updates.items():
        setattr(winner, column, value)

    merge = OrganizationMerge(
        workspace_id=workspace_id,
        winner_id=winner.id,
        loser_id=loser.id,
        merged_by_id=user_id,
        field_choices=field_choices,
        winner_before=before,
        winner_after=after,
        handler_data={},
    )
    session.add(merge)
    await session.flush()

    ctx = MergeContext(session, workspace_id, winner, loser, merge, previous_domain)
    handler_data = {}
    for table, handler in sorted(_HANDLERS.items()):
        handler_data[table] = await handler.merge(ctx)
    merge.handler_data = handler_data
    await session.flush()
    return merge


async def revert_merge(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    merge_id: uuid.UUID,
    user_id: uuid.UUID | None,
) -> tuple[OrganizationMerge, list[str]]:
    """Undo a merge from its record. Returns the record and what could not be restored.

    Winner fields and combined contacts are restored only while they still hold the merged value,
    so edits made after the merge are kept and reported as conflicts. Flushes but does not commit.
    """
    merge = await session.scalar(
        scoped_select(OrganizationMerge, workspace_id)
        .where(OrganizationMerge.id == merge_id)
        .with_for_update()
    )
    if merge is None:
        raise AppError("not_found", "Merge not found.", 404)
    if merge.reverted_at is not None:
        raise AppError("already_reverted", "This merge was already undone.", 409)
    orgs = await _lock_pair(session, workspace_id, merge.winner_id, merge.loser_id)
    winner, loser = orgs[merge.winner_id], orgs[merge.loser_id]
    if winner.merged_into_id is not None:
        raise AppError(
            "winner_merged",
            "The surviving organization was merged again later. Undo that merge first.",
            409,
        )
    if loser.merged_into_id != winner.id:
        raise AppError("merge_inconsistent", "This merge can no longer be undone.", 409)

    ctx = MergeContext(session, workspace_id, winner, loser, merge)
    for table, handler in sorted(_HANDLERS.items(), reverse=True):
        await handler.revert(ctx, merge.handler_data.get(table, {}))

    for name, merged_values in merge.winner_after.items():
        if all(_to_json(getattr(winner, c)) == v for c, v in merged_values.items()):
            for column, value in merge.winner_before[name].items():
                setattr(winner, column, _from_json(column, value))
        else:
            ctx.conflicts.append(f"{name} was changed after the merge and was left as is.")
    # Free the winner's copy of the loser's domain before the loser rejoins the unique index.
    await session.flush()
    loser.merged_into_id = None
    loser.merged_at = None
    merge.reverted_at = datetime.now(UTC)
    merge.reverted_by_id = user_id
    await session.flush()
    return merge, ctx.conflicts


async def has_active_merges(session: AsyncSession, org_id: uuid.UUID) -> bool:
    found = await session.scalar(
        select(OrganizationMerge.id)
        .where(OrganizationMerge.winner_id == org_id, OrganizationMerge.reverted_at.is_(None))
        .limit(1)
    )
    return found is not None


async def domain_alias_owner(
    session: AsyncSession, workspace_id: uuid.UUID, domain: str
) -> uuid.UUID | None:
    return await session.scalar(
        select(OrganizationDomainAlias.organization_id).where(
            OrganizationDomainAlias.workspace_id == workspace_id,
            OrganizationDomainAlias.domain == domain,
        )
    )
