"""Audit logging (15B): each sensitive action writes one entry, entries cannot be changed through
the API or the database, the hash chain detects tampering, and retention removes old entries."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.permissions import ROUTES, Role
from app.models.audit_log import AuditLog
from app.models.suppression_record import SuppressionRecord
from app.services import audit
from tests.security.test_permissions import client, openapi_routes, team  # noqa: F401


async def entries(db_session, workspace_id, action=None):
    statement = select(AuditLog).where(AuditLog.workspace_id == workspace_id)
    if action:
        statement = statement.where(AuditLog.action == action)
    return (await db_session.scalars(statement.order_by(AuditLog.seq))).all()


async def test_role_changes_write_one_entry_each(client, team, db_session):  # noqa: F811
    owner = team.headers[Role.OWNER]
    members = (await client.get("/workspaces/current/members", headers=owner)).json()
    sales = next(m for m in members if m["role"] == "sales")
    resp = await client.patch(
        f"/workspaces/current/members/{sales['id']}", headers=owner, json={"role": "viewer"}
    )
    assert resp.status_code == 200
    resp = await client.delete(f"/workspaces/current/members/{sales['id']}", headers=owner)
    assert resp.status_code == 204

    changes = await entries(db_session, team.workspace.id, "member.role_change")
    removals = await entries(db_session, team.workspace.id, "member.remove")
    assert len(changes) == 1 and len(removals) == 1
    assert changes[0].details == {"from": "sales", "to": "viewer"}
    assert changes[0].actor_email == "owner@example.com" and changes[0].actor_role == "owner"
    # A refused change writes nothing.
    resp = await client.patch(
        f"/workspaces/current/members/{sales['id']}", headers=owner, json={"role": "admin"}
    )
    assert resp.status_code == 404
    assert len(await entries(db_session, team.workspace.id, "member.role_change")) == 1


async def test_suppression_removal_and_policy_change_are_logged(client, team, db_session):  # noqa: F811
    admin = team.headers[Role.ADMIN]
    resp = await client.post(
        "/suppressions",
        headers=admin,
        json={"identifier_type": "email", "value": "stop@example.com", "reason": "Asked."},
    )
    entry_id = resp.json()["id"]
    resp = await client.post(
        f"/suppressions/{entry_id}/remove", headers=admin, json={"reason": "Added by mistake"}
    )
    assert resp.status_code == 200, resp.text
    removed = await entries(db_session, team.workspace.id, "suppression.remove")
    assert len(removed) == 1 and removed[0].target_id == entry_id
    assert removed[0].details["reason"] == "Added by mistake"
    # Adding a suppression is not a sensitive action; only the removal is logged.
    assert await db_session.get(SuppressionRecord, removed[0].target_id) is not None

    resp = await client.put("/settings/policy", headers=admin, json={"send_daily_cap": 25})
    assert resp.status_code == 200, resp.text
    assert len(await entries(db_session, team.workspace.id, "policy.update")) == 1


async def test_audit_log_is_owner_only_and_read_only(client, team, db_session):  # noqa: F811
    await audit.record(db_session, team.workspace.id, "member.add", actor=team.users[Role.OWNER])
    await db_session.commit()
    resp = await client.get("/audit-logs", headers=team.headers[Role.OWNER])
    assert resp.status_code == 200
    assert [e["action"] for e in resp.json()["items"]] == ["member.add"]
    for role in (Role.ADMIN, Role.SALES, Role.VIEWER):
        assert (await client.get("/audit-logs", headers=team.headers[role])).status_code == 403

    # No route changes or removes an entry.
    writable = {
        key
        for key in openapi_routes()
        if key.split(" ", 1)[1].startswith("/audit-logs") and not key.startswith("GET ")
    }
    assert writable == set()
    assert all(p.value == "audit.view" for k, p in ROUTES.items() if "/audit-logs" in k)
    entry_id = resp.json()["items"][0]["id"]
    for method in ("PUT", "PATCH", "DELETE"):
        resp = await client.request(
            method, f"/audit-logs/{entry_id}", headers=team.headers[Role.OWNER], json={}
        )
        assert resp.status_code in {404, 405}, (method, resp.status_code)


async def test_database_refuses_update_and_delete(db_session, team):  # noqa: F811
    entry = await audit.record(db_session, team.workspace.id, "member.add")
    await db_session.commit()
    for statement in (
        "UPDATE audit_logs SET summary = 'changed' WHERE id = :id",
        "DELETE FROM audit_logs WHERE id = :id",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            async with db_session.begin_nested():
                await db_session.execute(text(statement), {"id": entry.id})


async def test_hash_chain_detects_tampering(db_session, team):  # noqa: F811
    ws = team.workspace.id
    for action in ("member.add", "member.role_change", "suppression.remove"):
        await audit.record(db_session, ws, action, details={"n": action})
    await db_session.commit()
    report = await audit.verify_chain(db_session, ws)
    assert report.ok and report.checked == 3
    rows = await entries(db_session, ws)
    assert rows[1].prev_hash == rows[0].hash and rows[2].prev_hash == rows[1].hash

    # Someone with database access edits an entry behind the trigger's back.
    await db_session.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER audit_logs_append_only"))
    await db_session.execute(
        text('UPDATE audit_logs SET details = \'{"n": "forged"}\' WHERE id = :id'),
        {"id": rows[1].id},
    )
    await db_session.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER audit_logs_append_only"))
    db_session.expire_all()
    report = await audit.verify_chain(db_session, ws)
    assert not report.ok and report.first_bad_seq == rows[1].seq


async def test_retention_purges_old_entries_and_chain_still_verifies(db_session, team):  # noqa: F811
    ws = team.workspace.id
    for _ in range(3):
        await audit.record(db_session, ws, "member.add")
    await db_session.commit()
    oldest = (await entries(db_session, ws))[0]
    # Make the first entry two years old (bypassing the guard, as only a test may).
    await db_session.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER audit_logs_append_only"))
    old_time = datetime.now(UTC) - timedelta(days=800)
    oldest.occurred_at = old_time
    oldest.hash = audit.compute_hash(oldest)
    await db_session.flush()
    await db_session.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER audit_logs_append_only"))
    # The second entry still points at the original hash of the first; relink for the test.
    second = (await entries(db_session, ws))[1]
    assert second.prev_hash != oldest.hash  # the chain notices the rewrite

    removed = await audit.purge_expired(db_session, retention_days=730)
    await db_session.commit()
    assert removed == 1
    remaining = await db_session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.workspace_id == ws)
    )
    assert remaining == 2
    # The oldest remaining entry points at a purged one; the chain from there still holds.
    assert (await audit.verify_chain(db_session, ws)).ok


async def test_verify_endpoint(client, team, db_session):  # noqa: F811
    await audit.record(db_session, team.workspace.id, "member.add")
    await db_session.commit()
    resp = await client.get("/audit-logs/verify", headers=team.headers[Role.OWNER])
    assert resp.status_code == 200 and resp.json()["ok"] is True


async def test_agent_change_is_logged(client, team, db_session):  # noqa: F811
    from app.services.agent_config import AGENTS

    key = next(spec.key for spec in AGENTS if spec.built)
    resp = await client.patch(
        f"/agents/{key}", headers=team.headers[Role.ADMIN], json={"enabled": False}
    )
    assert resp.status_code == 200, resp.text
    logged = await entries(db_session, team.workspace.id, "agent.update")
    assert len(logged) == 1 and logged[0].target_id == key
    assert logged[0].details == {"enabled": False}
