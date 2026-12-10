"""Queue a sample job and watch it run.  Needs the worker:  make worker

make job-demo              # echo job
make job-demo t=always_fail
"""

import asyncio
import sys

from sqlalchemy import select

from app.db.session import get_engine, get_sessionmaker
from app.models.job import Job
from app.models.user import User
from app.services.jobs import enqueue_job
from app.services.tenancy import ensure_default_workspace


async def run(job_type: str) -> int:
    async with get_sessionmaker()() as session:
        user = await session.scalar(select(User).order_by(User.created_at).limit(1))
        if user is None:
            print("No users yet. Run: make create-user")
            return 1
        workspace = await ensure_default_workspace(session, user)
        job = await enqueue_job(session, workspace.id, job_type, {"message": "hello"})
        job_id = job.id
    print(f"queued {job_type} job {job_id}")

    last = None
    for _ in range(80):
        async with get_sessionmaker()() as session:
            row = await session.get(Job, job_id)
            if row is None:
                print(f"Job {job_id} disappeared.")
                return 1
            line = (row.status, row.progress, row.attempts)
            if line != last:
                print(f"  status={row.status} progress={row.progress} attempts={row.attempts}")
                last = line
            if row.status in ("succeeded", "failed"):
                print(f"result={row.result} error={row.error}")
                return 0
        await asyncio.sleep(0.5)
    print("Timed out. Is the worker running? Start it with: make worker")
    return 1


async def main(job_type: str) -> int:
    try:
        return await run(job_type)
    finally:
        await get_engine().dispose()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "echo")))
