"""Every table that points at an organization must say how a merge moves its rows (2G).

If this fails after you added a table: write a MergeHandler for it and call
register_merge_handler() in a module that app.main imports. See app/services/merge.py.
"""

import uuid

from sqlalchemy import Column, ForeignKey, MetaData, Table
from sqlalchemy.dialects.postgresql import UUID

import app.main  # noqa: F401  imports every router, and so every module that registers a handler
import app.models  # noqa: F401
from app.db.base import Base
from app.services.merge import merge_handlers, tables_needing_handlers, unregistered_tables


def test_every_table_referencing_organizations_has_a_merge_handler():
    missing = unregistered_tables(Base.metadata)
    assert missing == [], (
        f"No merge handler registered for {missing}. Merging two organizations would leave these "
        "rows on the merged one. Register a MergeHandler (app/services/merge.py)."
    )


def test_known_tables_are_covered():
    assert {"organization_contacts", "organization_domain_aliases"} <= set(merge_handlers())


def test_registry_check_catches_a_forgotten_table():
    metadata = MetaData()
    Table("organizations", metadata, Column("id", UUID(as_uuid=True), primary_key=True))
    Table(
        "organization_contacts",
        metadata,
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("organization_id", ForeignKey("organizations.id")),
    )
    Table(
        "forgotten_notes",
        metadata,
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("organization_id", ForeignKey("organizations.id")),
    )
    Table(
        "no_fk_but_named",
        metadata,
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("organization_id", UUID(as_uuid=True), default=uuid.uuid4),
    )
    Table(
        "other_fk_name",
        metadata,
        Column("id", UUID(as_uuid=True), primary_key=True),
        Column("client_org", ForeignKey("organizations.id")),
    )
    assert tables_needing_handlers(metadata) == {
        "organization_contacts",
        "forgotten_notes",
        "no_fk_but_named",
        "other_fk_name",
    }
    assert unregistered_tables(metadata) == ["forgotten_notes", "no_fk_but_named", "other_fk_name"]
