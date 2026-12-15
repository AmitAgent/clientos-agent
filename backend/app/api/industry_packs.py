"""Industry packs API (5E): read-only, the same for every workspace.

Every response carries ``kind: "hypotheses"`` and a note, and every pain point has
``status: "hypothesis"``: packs describe an industry, never a particular organization.
"""

from typing import Any

from fastapi import APIRouter, Query

from app.api.deps import CurrentUser
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.schemas.industry_packs import IndustryPackRead, IndustryPackSummary, PackList
from app.services.industry_packs import HYPOTHESIS_NOTE, IndustryPack, get_packs, pack_for

router = APIRouter(prefix="/industry-packs", tags=["industry-packs"], dependencies=Authorized)


def summary(pack: IndustryPack) -> IndustryPackSummary:
    return IndustryPackSummary(
        industry=pack.industry,
        name=pack.name,
        summary=pack.summary,
        generic=pack.is_generic,
        sub_industries=list(pack.sub_industries),
        departments=len(pack.departments),
        workflows=len(pack.workflows),
        pain_points=len(pack.pain_points),
    )


def full(pack: IndustryPack, requested: str | None) -> IndustryPackRead:
    data: dict[str, Any] = pack.model_dump(mode="json")
    for point in data["pain_points"]:
        point["status"] = "hypothesis"
    return IndustryPackRead(
        **data,
        kind="hypotheses",
        note=HYPOTHESIS_NOTE,
        generic=pack.is_generic,
        requested_industry=requested,
        fallback=requested is not None and pack.industry != requested,
    )


@router.get("", response_model=PackList)
async def list_packs(user: CurrentUser) -> PackList:
    packs = sorted(get_packs().values(), key=lambda p: (p.is_generic, p.name))
    return PackList(kind="hypotheses", note=HYPOTHESIS_NOTE, items=[summary(p) for p in packs])


@router.get("/{industry}", response_model=IndustryPackRead)
async def read_pack(
    industry: str,
    user: CurrentUser,
    fallback: bool = Query(False, description="Return the generic pack when there is none."),
) -> IndustryPackRead:
    packs = get_packs()
    if industry in packs:
        return full(packs[industry], industry)
    if fallback:
        return full(pack_for(industry, packs), industry)
    raise AppError("not_found", f"No industry pack for '{industry}'. Try fallback=true.", 404)
