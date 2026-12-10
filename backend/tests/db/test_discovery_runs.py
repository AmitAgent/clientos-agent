from decimal import Decimal

from app.integrations.discovery.fake import FakeDiscoveryProvider
from app.models.discovery_run import DiscoveryRun, DiscoveryRunStatus
from app.services.auth import create_user
from app.services.tenancy import create_workspace, get_scoped
from tests.test_discovery import SCHOOLS


async def test_discovery_run_round_trips(db_session):
    user = await create_user(db_session, "owner@example.com", "correct horse battery", "Owner")
    workspace = await create_workspace(db_session, "A", user)
    other = await create_workspace(db_session, "B", user)

    result = await FakeDiscoveryProvider().discover(SCHOOLS)
    run = DiscoveryRun(
        workspace_id=workspace.id,
        provider="fake",
        criteria=SCHOOLS.model_dump(mode="json"),
        created_by_id=user.id,
        status=DiscoveryRunStatus.SUCCEEDED.value,
        results_count=len(result.organizations),
        calls_made=result.calls_made,
        estimated_cost_usd=Decimal(str(result.estimated_cost_usd)),
    )
    db_session.add(run)
    await db_session.commit()

    loaded = await get_scoped(db_session, DiscoveryRun, run.id, workspace.id)
    assert loaded is not None
    assert loaded.criteria["location"] == "Patna, Bihar, India"
    assert loaded.results_count == 5
    assert loaded.estimated_cost_usd == Decimal("0")
    assert loaded.job_id is None and loaded.truncated is False
    assert await get_scoped(db_session, DiscoveryRun, run.id, other.id) is None
