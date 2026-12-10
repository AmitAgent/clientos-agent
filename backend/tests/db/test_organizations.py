import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.workspace import Workspace
from app.services.tenancy import scoped_select


async def make_workspace(session, name="ws"):
    workspace = Workspace(name=name)
    session.add(workspace)
    await session.flush()
    return workspace


def make_org(workspace, name="Acme", domain=None):
    return Organization(
        workspace_id=workspace.id,
        name=name,
        normalized_name=name.lower(),
        normalized_domain=domain,
    )


async def test_same_domain_twice_in_one_workspace_is_rejected(db_session):
    ws = await make_workspace(db_session)
    db_session.add(make_org(ws, "Acme", "acme.com"))
    await db_session.flush()

    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            db_session.add(make_org(ws, "Acme Copy", "acme.com"))
            await db_session.flush()


async def test_same_domain_in_another_workspace_is_allowed(db_session):
    ws_a = await make_workspace(db_session, "a")
    ws_b = await make_workspace(db_session, "b")
    db_session.add_all([make_org(ws_a, "Acme", "acme.com"), make_org(ws_b, "Acme", "acme.com")])

    await db_session.flush()


async def test_organizations_without_a_domain_may_repeat(db_session):
    ws = await make_workspace(db_session)
    db_session.add_all([make_org(ws, "No Site One"), make_org(ws, "No Site Two")])

    await db_session.flush()


async def test_deleting_an_organization_removes_its_contacts(db_session):
    ws = await make_workspace(db_session)
    org = make_org(ws, "Acme", "acme.com")
    db_session.add(org)
    await db_session.flush()
    db_session.add_all(
        [
            OrganizationContact(workspace_id=ws.id, organization_id=org.id, name="Ann"),
            OrganizationContact(workspace_id=ws.id, organization_id=org.id, name="Bob"),
        ]
    )
    await db_session.flush()

    await db_session.execute(delete(Organization).where(Organization.id == org.id))

    remaining = await db_session.scalar(
        select(func.count())
        .select_from(OrganizationContact)
        .where(OrganizationContact.workspace_id == ws.id)
    )
    assert remaining == 0


async def test_contact_defaults(db_session):
    ws = await make_workspace(db_session)
    org = make_org(ws)
    db_session.add(org)
    await db_session.flush()
    contact = OrganizationContact(workspace_id=ws.id, organization_id=org.id, email="a@acme.com")
    db_session.add(contact)
    await db_session.flush()

    assert contact.email_validity == "unknown"
    assert contact.is_publicly_listed is False
    assert contact.is_decision_maker is False
    assert contact.source == "manual"


async def test_scoped_select_never_returns_another_workspaces_organizations(db_session):
    ws_a = await make_workspace(db_session, "a")
    ws_b = await make_workspace(db_session, "b")
    db_session.add_all([make_org(ws_a, "Alpha"), make_org(ws_b, "Beta")])
    await db_session.flush()

    rows = (await db_session.scalars(scoped_select(Organization, ws_a.id))).all()

    assert [o.name for o in rows] == ["Alpha"]
