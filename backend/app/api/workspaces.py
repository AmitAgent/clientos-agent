from fastapi import APIRouter

from app.api.deps import CurrentWorkspace
from app.schemas.workspace import WorkspaceRead

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


@router.get("/current", response_model=WorkspaceRead)
async def current_workspace(workspace: CurrentWorkspace) -> WorkspaceRead:
    return WorkspaceRead.model_validate(workspace)
