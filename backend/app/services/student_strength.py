"""Student strength of an institute (Institute OS qualification).

The number is never estimated: it is stored only together with where it came from. Unknown stays
empty. The API and the CSV import share these rules.
"""

import re
from datetime import UTC, date, datetime, timedelta

MAX_STUDENTS = 1_000_000
_NUMBER = re.compile(r"\d[\d,]*")


def parse_strength(text: str) -> int:
    """'1,200' -> 1200. Ranges and guesses such as '500-600' or '~500' are refused."""
    if not _NUMBER.fullmatch(text) or not 1 <= (value := int(text.replace(",", ""))) <= (
        MAX_STUDENTS
    ):
        raise ValueError(f"Student strength must be a whole number from 1 to {MAX_STUDENTS}.")
    return value


def parse_verified_at(text: str) -> date:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Student strength verified date must look like 2026-12-31.") from exc


def check_strength(strength: int | None, source: str | None, verified_at: date | None) -> None:
    """Raise ValueError when the three fields do not belong together."""
    if strength is None:
        if source or verified_at:
            raise ValueError("Student strength is empty: clear its source and verified date too.")
        return
    if not source:
        raise ValueError("Student strength source is required when a strength is given.")
    # One day of slack: it is already tomorrow in India while UTC is still on today.
    if verified_at and verified_at > datetime.now(UTC).date() + timedelta(days=1):
        raise ValueError("Student strength verified date cannot be in the future.")
