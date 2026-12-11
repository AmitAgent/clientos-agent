"""Read replies waiting in Mailpit into conversations (9G, development).

Send a reply to the Reply-To address of an email in Mailpit (http://127.0.0.1:8025), for example
with ``swaks`` or any SMTP client pointed at 127.0.0.1:1025, then run:  make mail-ingest
"""

import asyncio

from app.core.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.jobs.ingest_email import poll_mailpit


async def main() -> None:
    async with get_sessionmaker()() as session:
        counts = await poll_mailpit(session, get_settings())
    await get_engine().dispose()
    print(", ".join(f"{k}: {v}" for k, v in sorted(counts.items())))


if __name__ == "__main__":
    asyncio.run(main())
