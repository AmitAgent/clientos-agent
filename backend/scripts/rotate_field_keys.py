"""Re-encrypt every encrypted field with the current key (15C).

    make rotate-field-keys

Put the new key first in FIELD_ENCRYPTION_KEYS (keeping the old ones after it), run this, then
remove the old keys. Plaintext rows written before encryption was enabled are encrypted too.
Safe to re-run; works in batches.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from app.core.crypto import rotate
from app.db.session import get_sessionmaker

# table -> encrypted text column
ENCRYPTED = {
    "communication_logs": "body",
    "unmatched_emails": "body",
    "unmatched_whatsapp": "body",
}
BATCH = 500


async def rotate_table(table: str, column: str) -> int:
    done = 0
    last = "00000000-0000-0000-0000-000000000000"
    async with get_sessionmaker()() as session:
        while True:
            rows = (
                await session.execute(
                    text(
                        f"SELECT id, {column} FROM {table} WHERE id > :last "
                        f"ORDER BY id LIMIT {BATCH}"
                    ),
                    {"last": last},
                )
            ).all()
            if not rows:
                break
            for row_id, value in rows:
                if value is None:
                    continue
                await session.execute(
                    text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                    {"v": rotate(value), "id": row_id},
                )
                done += 1
            await session.commit()
            last = str(rows[-1][0])
    return done


async def main() -> None:
    for table, column in ENCRYPTED.items():
        count = await rotate_table(table, column)
        print(f"{table}.{column}: {count} rows re-encrypted")


if __name__ == "__main__":
    asyncio.run(main())
