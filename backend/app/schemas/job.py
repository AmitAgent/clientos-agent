import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    type: str
    status: str
    progress: int
    result: dict[str, Any] | None
    error: str | None
    attempts: int
    max_tries: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
