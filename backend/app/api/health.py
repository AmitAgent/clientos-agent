from fastapi import APIRouter, Request

from app import __version__

router = APIRouter(tags=["system"])


@router.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process is up. Database and Redis checks arrive with 1D and 1J."""
    return {"status": "ok"}


@router.get("/version")
async def version(request: Request) -> dict[str, str]:
    settings = request.app.state.settings
    return {
        "name": "clientos-backend",
        "version": __version__,
        "environment": settings.app_env,
        "git_sha": settings.git_sha,
    }
