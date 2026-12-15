"""Backups (15H): a Postgres dump and Qdrant snapshots, to a folder or a Cloud Storage bucket.

    uv run python -m scripts.backup --to ./backups              # local folder
    uv run python -m scripts.backup --to gs://my-bucket/staging  # Cloud Storage (on Google Cloud)

In production this runs nightly as the Cloud Run job ``clientos-<env>-backup`` (the backend
image's ``backup`` role, scheduled by Cloud Scheduler; see infra/deploy/provision.sh). Cloud SQL's
own automated backups and point-in-time recovery run as well; this dump is the independent,
portable copy. The bucket deletes objects after 35 days.

Writes ``<stamp>/postgres.dump`` (pg_dump custom format), one
``<stamp>/qdrant/<collection>.snapshot`` per collection, and ``<stamp>/manifest.json``
(sizes, sha256, row counts of every table, the Alembic revision), which
``scripts.restore_drill`` checks a restore against.

Needs ``pg_dump`` on PATH (the backend image has it). Upload to ``gs://`` uses the instance's
service account from the metadata server, so it only works on Google Cloud.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings

METADATA_TOKEN = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
)


def libpq_url(database_url: str) -> str:
    """The SQLAlchemy URL as a libpq URL for pg_dump / pg_restore (the driver part dropped)."""
    url = make_url(database_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def table_counts(database_url: str) -> dict[str, int]:
    """Row count of every table in the public schema (what a restore must reproduce)."""
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            tables = (
                await conn.scalars(
                    text(
                        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                        "ORDER BY tablename"
                    )
                )
            ).all()
            counts = {}
            for table in tables:
                counts[table] = int(await conn.scalar(text(f'SELECT count(*) FROM "{table}"')))
            return counts
    finally:
        await engine.dispose()


async def alembic_revision(database_url: str) -> str | None:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            return await conn.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:
        return None
    finally:
        await engine.dispose()


def dump_postgres(database_url: str, out: Path) -> None:
    pg_dump = os.environ.get("PG_DUMP", "pg_dump")
    subprocess.run(  # noqa: S603
        [
            pg_dump,
            "--format=custom",
            "--no-owner",
            "--no-privileges",
            f"--file={out}",
            libpq_url(database_url),
        ],
        check=True,
    )


async def snapshot_qdrant(qdrant_url: str, api_key: str | None, folder: Path) -> list[str]:
    """Create, download and delete a snapshot of every collection. Returns the names."""
    headers = {"api-key": api_key} if api_key else {}
    names: list[str] = []
    async with httpx.AsyncClient(base_url=qdrant_url, headers=headers, timeout=300) as client:
        listing = (await client.get("/collections")).raise_for_status().json()
        for item in listing["result"]["collections"]:
            name = item["name"]
            made = (await client.post(f"/collections/{name}/snapshots")).raise_for_status().json()
            snap = made["result"]["name"]
            folder.mkdir(parents=True, exist_ok=True)
            async with client.stream("GET", f"/collections/{name}/snapshots/{snap}") as resp:
                resp.raise_for_status()
                with (folder / f"{name}.snapshot").open("wb") as handle:
                    async for chunk in resp.aiter_bytes():
                        handle.write(chunk)
            await client.delete(f"/collections/{name}/snapshots/{snap}")
            names.append(name)
    return names


def gcs_upload(local: Path, bucket_path: str) -> None:
    bucket, _, prefix = bucket_path.removeprefix("gs://").partition("/")
    token = httpx.get(METADATA_TOKEN, headers={"Metadata-Flavor": "Google"}, timeout=10)
    token.raise_for_status()
    auth = {"Authorization": f"Bearer {token.json()['access_token']}"}
    for path in sorted(p for p in local.rglob("*") if p.is_file()):
        name = "/".join(filter(None, [prefix, str(path.relative_to(local.parent))]))
        with path.open("rb") as handle:
            resp = httpx.post(
                f"https://storage.googleapis.com/upload/storage/v1/b/{bucket}/o",
                params={"uploadType": "media", "name": name},
                headers={**auth, "Content-Type": "application/octet-stream"},
                content=handle,
                timeout=600,
            )
        resp.raise_for_status()
        print(f"uploaded gs://{bucket}/{quote(name)}")


async def backup(target: str, *, with_qdrant: bool = True, database_url: str | None = None) -> Path:
    settings = get_settings()
    database_url = database_url or settings.database_url
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    remote = target.startswith("gs://")
    base = Path(tempfile.mkdtemp(prefix="clientos-backup-")) if remote else Path(target)
    folder = base / stamp
    folder.mkdir(parents=True, exist_ok=True)

    started = time.monotonic()
    counts = await table_counts(database_url)
    revision = await alembic_revision(database_url)
    dump_postgres(database_url, folder / "postgres.dump")
    collections: list[str] = []
    if with_qdrant and settings.vector_store == "qdrant":
        key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        collections = await snapshot_qdrant(settings.qdrant_url, key, folder / "qdrant")

    files: dict[str, Any] = {}
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        files[str(path.relative_to(folder))] = {
            "bytes": path.stat().st_size,
            "sha256": sha256(path),
        }
    manifest = {
        "created_at": stamp,
        "alembic_revision": revision,
        "git_sha": settings.git_sha,
        "tables": counts,
        "qdrant_collections": collections,
        "files": files,
        "seconds": round(time.monotonic() - started, 1),
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(
        f"backup {stamp}: {sum(counts.values())} rows in {len(counts)} tables, "
        f"{len(collections)} Qdrant collections, {manifest['seconds']}s"
    )
    if remote:
        gcs_upload(folder, target)
        shutil.rmtree(base)
    return folder


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--to",
        default=os.environ.get("BACKUP_TARGET", "./backups"),
        help="folder or gs://bucket/prefix (default BACKUP_TARGET or ./backups)",
    )
    parser.add_argument("--no-qdrant", action="store_true", help="skip Qdrant snapshots")
    args = parser.parse_args()
    try:
        asyncio.run(backup(args.to, with_qdrant=not args.no_qdrant))
    except (subprocess.CalledProcessError, httpx.HTTPError) as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
