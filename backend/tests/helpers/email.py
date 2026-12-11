"""Email test helpers (9A-9H): a job queue that records instead of reaching Redis, and a runner
that processes the recorded jobs in the test's session."""

import uuid

from app.jobs.runner import process_job


class RecordedQueue:
    def __init__(self) -> None:
        self.ids: list[uuid.UUID] = []

    async def __call__(self, job_id: uuid.UUID) -> None:
        self.ids.append(job_id)

    async def run(self, session, attempt: int = 1) -> list[str]:
        """Process every recorded job once; returns the outcomes."""
        ids, self.ids = self.ids, []
        return [await process_job(session, job_id, attempt) for job_id in ids]
