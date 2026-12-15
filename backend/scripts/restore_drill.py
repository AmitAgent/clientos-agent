"""Restore drill (15H): restore a backup into a scratch database and prove it is complete.

    uv run python -m scripts.restore_drill ./backups/20261212T101500Z
    uv run python -m scripts.restore_drill --latest ./backups

Steps: checks every file's sha256 against the manifest, creates a scratch database
(``<db>_restore_drill``, dropped first if left over), runs ``pg_restore`` into it, compares the
row count of every table with the manifest, verifies each workspace's audit-log hash chain in the
restored copy, then drops the scratch database (``--keep`` leaves it). Prints the time taken:
record it in docs/RUNBOOK.md. Never touches the live database.

Qdrant snapshots are checked by checksum only; restoring one is ``PUT
/collections/<name>/snapshots/upload`` (see docs/RUNBOOK.md), and the knowledge index can
always be rebuilt from Postgres by re-indexing (5C), so Postgres is the record that matters.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.config import get_settings
from scripts.backup import libpq_url, sha256, table_counts

# A newer pg_dump (17+) writes settings an older server does not know; restoring into the same
# major version as production is what matters, and these lines change nothing about the data.
HARMLESS = ('unrecognized configuration parameter "transaction_timeout"',)


def restore_errors(stderr: str) -> list[str]:
    """pg_restore's error lines, minus the known harmless version-skew ones."""
    lines = [line for line in stderr.splitlines() if "error:" in line]
    return [line for line in lines if not any(h in line for h in HARMLESS)]


def scratch_url(database_url: str) -> tuple[str, str]:
    url = make_url(database_url)
    name = f"{url.database}_restore_drill"
    return url.set(database=name).render_as_string(hide_password=False), name


async def recreate(database_url: str, name: str) -> None:
    admin = make_url(database_url).set(database="postgres").render_as_string(hide_password=False)
    engine = create_async_engine(admin, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            await conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await engine.dispose()


async def drop(database_url: str, name: str) -> None:
    admin = make_url(database_url).set(database="postgres").render_as_string(hide_password=False)
    engine = create_async_engine(admin, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await engine.dispose()


async def verify_audit(database_url: str) -> tuple[int, list[str]]:
    from app.models.audit_log import AuditLog
    from app.services import audit

    engine = create_async_engine(database_url)
    problems: list[str] = []
    try:
        async with AsyncSession(engine) as session:
            workspaces = (await session.scalars(select(AuditLog.workspace_id).distinct())).all()
            for ws in workspaces:
                report = await audit.verify_chain(session, ws)
                if not report.ok:
                    problems.append(
                        f"audit chain broken in workspace {ws} at seq {report.first_bad_seq}"
                    )
            return len(workspaces), problems
    finally:
        await engine.dispose()


SEED_ORGS = 40
SEED_MESSAGES_PER_ORG = 5
SEED_BODY = "Namaste, following up on the quote for order {i}."


async def seed_source(database_url: str) -> dict[str, int]:
    """Migrate a scratch database and fill it with a known record set (self-test)."""
    from app.models.communication import CommunicationLog
    from app.models.organization import Organization
    from app.models.organization_contact import OrganizationContact
    from app.services import audit
    from app.services.auth import create_user
    from app.services.tenancy import create_workspace

    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        check=True,
        env={**os.environ, "DATABASE_URL": database_url},
        capture_output=True,
    )
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            owner = await create_user(session, "drill@example.com", "restore drill password")
            ws = await create_workspace(session, "Restore drill", owner)
            for i in range(SEED_ORGS):
                org = Organization(
                    workspace_id=ws.id, name=f"Drill Org {i}", normalized_name=f"drill org {i}"
                )
                session.add(org)
                await session.flush()
                session.add(
                    OrganizationContact(
                        workspace_id=ws.id,
                        organization_id=org.id,
                        name=f"Contact {i}",
                        email=f"contact{i}@drill.example",
                    )
                )
                for _ in range(SEED_MESSAGES_PER_ORG):
                    session.add(
                        CommunicationLog(
                            workspace_id=ws.id,
                            organization_id=org.id,
                            channel="email",
                            direction="outbound",
                            status="sent",
                            body=SEED_BODY.format(i=i),
                        )
                    )
                await audit.record(session, ws.id, "proposal.export", actor=owner, target_id=org.id)
            await session.commit()
    finally:
        await engine.dispose()
    return {"organizations": SEED_ORGS, "messages": SEED_ORGS * SEED_MESSAGES_PER_ORG}


async def check_content(database_url: str) -> list[str]:
    """Encrypted bodies decrypt with the current keys after the restore (self-test)."""
    from app.models.communication import CommunicationLog

    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine) as session:
            bodies = (await session.scalars(select(CommunicationLog.body))).all()
            raw = await session.scalar(text("SELECT body FROM communication_logs LIMIT 1"))
    finally:
        await engine.dispose()
    problems = []
    if not raw or not str(raw).startswith("enc:v1:"):
        problems.append("message bodies are not encrypted at rest in the restored copy")
    expected = sorted(
        SEED_BODY.format(i=i) for i in range(SEED_ORGS) for _ in range(SEED_MESSAGES_PER_ORG)
    )
    if sorted(b or "" for b in bodies) != expected:
        problems.append("restored message bodies differ from the seeded ones")
    return problems


async def self_test(keep: bool = False) -> int:
    """Seed a scratch source database, back it up, restore it, check counts and content."""
    import tempfile

    from scripts.backup import backup

    settings = get_settings()
    source = make_url(settings.database_url)
    source_name = f"{source.database}_drill_source"
    source_url = source.set(database=source_name).render_as_string(hide_password=False)
    await recreate(settings.database_url, source_name)
    try:
        seeded = await seed_source(source_url)
        print(f"seeded {seeded}")
        folder = await backup(
            tempfile.mkdtemp(prefix="clientos-drill-"), with_qdrant=False, database_url=source_url
        )
        return await drill(folder, keep=keep, content_check=True)
    finally:
        await drop(settings.database_url, source_name)


async def drill(folder: Path, keep: bool = False, content_check: bool = False) -> int:
    settings = get_settings()
    manifest = json.loads((folder / "manifest.json").read_text())
    started = time.monotonic()
    problems: list[str] = []

    for rel, info in manifest["files"].items():
        if sha256(folder / rel) != info["sha256"]:
            problems.append(f"checksum mismatch: {rel}")
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1

    url, name = scratch_url(settings.database_url)
    await recreate(settings.database_url, name)
    pg_restore = os.environ.get("PG_RESTORE", "pg_restore")
    result = subprocess.run(  # noqa: S603
        [
            pg_restore,
            "--no-owner",
            "--no-privileges",
            f"--dbname={libpq_url(url)}",
            str(folder / "postgres.dump"),
        ],
        capture_output=True,
        text=True,
    )
    errors = restore_errors(result.stderr)
    if result.returncode != 0 and errors:
        print(result.stderr, file=sys.stderr)
        problems += errors
    restored_at = time.monotonic()
    counts = await table_counts(url)
    for table, expected in manifest["tables"].items():
        got = counts.get(table)
        if got != expected:
            problems.append(f"{table}: expected {expected} rows, restored {got}")
    chains, chain_problems = await verify_audit(url)
    problems += chain_problems
    if content_check:
        problems += await check_content(url)
    if not keep:
        await drop(settings.database_url, name)

    total = time.monotonic() - started
    rows = sum(manifest["tables"].values())
    print(
        f"restore drill {manifest['created_at']}: {rows} rows in {len(manifest['tables'])} "
        f"tables, {chains} audit chains verified, restore {restored_at - started:.1f}s, "
        f"total {total:.1f}s"
    )
    if problems:
        print("FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    print("restore drill passed")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "path", nargs="?", help="a backup folder, or with --latest the folder holding them"
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="seed a scratch database with known records, back it up and restore it",
    )
    parser.add_argument("--latest", action="store_true", help="use the newest backup in path")
    parser.add_argument("--keep", action="store_true", help="keep the scratch database")
    args = parser.parse_args()
    if args.self_test:
        sys.exit(asyncio.run(self_test(keep=args.keep)))
    if not args.path:
        parser.error("give a backup folder, or --self-test")
    folder = Path(args.path)
    if args.latest:
        folder = max(p for p in folder.iterdir() if (p / "manifest.json").exists())
    sys.exit(asyncio.run(drill(folder, keep=args.keep)))


if __name__ == "__main__":
    main()
