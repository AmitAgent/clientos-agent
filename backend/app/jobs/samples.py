"""Sample jobs used to prove the runner works. Real jobs arrive in later subphases."""

from typing import Any

from app.jobs.registry import JobContext, job


@job("echo")
async def echo(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    await ctx.set_progress(50)
    return {"echo": payload}


@job("always_fail")
async def always_fail(ctx: JobContext, payload: dict[str, Any]) -> None:
    raise RuntimeError("this job always fails")
