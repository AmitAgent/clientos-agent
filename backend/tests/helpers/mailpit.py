"""Mailpit (the development SMTP sink) from tests: find a message by subject."""

import httpx

from app.core.config import Settings


async def mailpit_search(settings: Settings, subject: str) -> list[dict]:
    base = settings.mailpit_api_url.rstrip("/")
    async with httpx.AsyncClient(timeout=10) as http:
        response = await http.get(f"{base}/api/v1/search", params={"query": f'subject:"{subject}"'})
        response.raise_for_status()
        return list(response.json().get("messages") or [])
