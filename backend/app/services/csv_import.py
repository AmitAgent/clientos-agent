"""CSV import (2E). Parsing and row analysis are pure; run_import writes to the database."""

import csv
import dataclasses
import io
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.events import ORGANIZATION_CREATED, dispatcher
from app.models.organization import Organization
from app.models.organization_merge import OrganizationDomainAlias
from app.services.duplicates import DuplicateConfig, DuplicateIndex, Match, Probe
from app.services.normalization import normalize_name, normalize_phone, normalize_website
from app.services.student_strength import check_strength, parse_strength, parse_verified_at

MAX_ROWS = 5000
MAX_FILE_BYTES = 2_000_000
BATCH_SIZE = 100
IMPORT_SOURCE = "csv"

FIELDS = (
    "name",
    "industry",
    "website",
    "phone",
    "country",
    "state",
    "city",
    "address",
    "notes",
    "student_strength",
    "student_strength_source",
    "student_strength_verified_at",
)
MAX_LENGTHS = {
    "name": 300,
    "industry": 100,
    "website": 500,
    "phone": 50,
    "country": 100,
    "state": 100,
    "city": 100,
    "address": 1000,
    "notes": 5000,
    "student_strength": 20,
    "student_strength_source": 500,
    "student_strength_verified_at": 20,
}
ALIASES: dict[str, tuple[str, ...]] = {
    "name": (
        "name",
        "organization",
        "organisation",
        "organization_name",
        "company",
        "company_name",
        "business",
        "business_name",
        "school",
        "school_name",
    ),
    "industry": ("industry", "sector", "category", "type"),
    "website": ("website", "web", "url", "site", "web_site", "homepage", "domain"),
    "phone": ("phone", "phone_number", "mobile", "telephone", "tel", "contact_number"),
    "country": ("country",),
    "state": ("state", "province", "region"),
    "city": ("city", "town", "district"),
    "address": ("address", "street_address", "location"),
    "notes": ("notes", "note", "comments", "remarks", "description"),
    "student_strength": ("student_strength", "students", "strength", "number_of_students"),
    "student_strength_source": ("student_strength_source", "strength_source"),
    "student_strength_verified_at": ("student_strength_verified_at", "strength_verified_at"),
}
_ALIAS_LOOKUP = {alias: field for field, names in ALIASES.items() for alias in names}

TEMPLATE_EXAMPLE = [
    "Sample School",
    "Education",
    "sample-school.example.com",
    "+91 98765 43210",
    "India",
    "Uttar Pradesh",
    "Lucknow",
    "12 Park Road",
    "Example row: delete it before importing",
    "450",
    "Told by the school office by phone",
    "2026-12-20",
]


class CsvError(ValueError):
    """The file as a whole cannot be imported. The message is shown to the user."""


@dataclass
class ParsedCsv:
    headers: list[str]
    mapping: dict[str, str | None]
    rows: list[tuple[int, dict[str, str]]]


@dataclass
class RowResult:
    row: int
    data: dict[str, str]
    status: str = "valid"
    message: str | None = None
    columns: dict[str, Any] | None = None
    key: tuple[str, str] | None = None
    duplicates: list[Match] = dataclasses.field(default_factory=list)


def normalize_header(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")


def auto_mapping(headers: list[str]) -> dict[str, str | None]:
    used: set[str] = set()
    mapping: dict[str, str | None] = {}
    for header in headers:
        field = _ALIAS_LOOKUP.get(normalize_header(header))
        if field and field not in used:
            mapping[header] = field
            used.add(field)
        else:
            mapping[header] = None
    return mapping


def parse_csv(content: bytes, overrides: dict[str, str | None] | None = None) -> ParsedCsv:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvError("The file must be UTF-8 encoded.") from exc

    reader = csv.reader(io.StringIO(text))
    records: list[tuple[int, list[str]]] = []
    try:
        headers = [cell.strip() for cell in next(reader)]
        for index, record in enumerate(reader, start=2):
            if not any(cell.strip() for cell in record):
                continue
            if len(records) >= MAX_ROWS:
                raise CsvError(f"At most {MAX_ROWS} rows can be imported at a time.")
            records.append((index, record))
    except StopIteration:
        raise CsvError("The file is empty.") from None
    except csv.Error as exc:
        raise CsvError("The file is not valid CSV.") from exc

    named = [h for h in headers if h]
    if len(set(named)) != len(named):
        raise CsvError("Two columns have the same name. Rename one and try again.")
    if not records:
        raise CsvError("The file has no data rows.")

    mapping = auto_mapping(headers)
    for header, field in (overrides or {}).items():
        if header not in mapping:
            continue
        if not field:
            mapping[header] = None
        elif field in FIELDS:
            mapping[header] = field
        else:
            raise CsvError(f"Unknown field '{field}'.")
    mapped = [f for f in mapping.values() if f]
    if len(set(mapped)) != len(mapped):
        raise CsvError("Two columns are mapped to the same field.")
    if "name" not in mapped:
        raise CsvError(
            "No column is mapped to Name. Rename a column to 'name' or choose one in the mapping."
        )

    columns = [(i, mapping[h]) for i, h in enumerate(headers) if mapping[h]]
    rows = [
        (
            index,
            {str(field): (record[i].strip() if i < len(record) else "") for i, field in columns},
        )
        for index, record in records
    ]
    return ParsedCsv(headers=headers, mapping=mapping, rows=rows)


def validate_row(row: int, data: dict[str, str], region: str) -> RowResult:
    result = RowResult(row=row, data=data)
    errors: list[str] = []
    for field, limit in MAX_LENGTHS.items():
        if len(data.get(field, "")) > limit:
            errors.append(
                f"{field.capitalize().replace('_', ' ')} is longer than {limit} characters."
            )

    columns: dict[str, Any] = {"source": IMPORT_SOURCE}
    name = data.get("name", "")
    if not name:
        errors.append("Name is required.")
    else:
        try:
            columns["name"] = name
            columns["normalized_name"] = normalize_name(name)
        except ValueError as exc:
            errors.append(str(exc))
    if data.get("website"):
        try:
            site, domain = normalize_website(data["website"])
            columns["website"], columns["normalized_domain"] = site, domain
        except ValueError as exc:
            errors.append(str(exc))
    if data.get("phone"):
        try:
            columns["phone_e164"] = normalize_phone(data["phone"], region)
        except ValueError as exc:
            errors.append(str(exc))
    for field in ("industry", "country", "state", "city", "address", "notes"):
        if data.get(field):
            columns[field] = data[field]

    try:
        strength, verified = (
            data.get("student_strength"),
            data.get("student_strength_verified_at"),
        )
        values = {
            "student_strength": parse_strength(strength) if strength else None,
            "student_strength_source": data.get("student_strength_source") or None,
            "student_strength_verified_at": parse_verified_at(verified) if verified else None,
        }
        check_strength(*values.values())  # type: ignore[arg-type]
        columns.update({k: v for k, v in values.items() if v is not None})
    except ValueError as exc:
        errors.append(str(exc))

    if errors:
        result.status = "invalid"
        result.message = " ".join(errors)
        return result

    result.columns = columns
    if "normalized_domain" in columns:
        result.key = ("domain", columns["normalized_domain"])
    else:
        city = str(columns.get("city", "")).casefold()
        result.key = ("name", f"{columns['normalized_name']}|{city}")
    return result


async def analyze(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    rows: list[tuple[int, dict[str, str]]],
    region: str,
    duplicate_config: DuplicateConfig | None = None,
) -> list[RowResult]:
    """Validate every row, mark rows that already exist, and attach possible duplicates.

    Possible duplicates (2F) are warnings only: the row stays valid and is never skipped.
    """
    results = [validate_row(number, data, region) for number, data in rows]
    candidates = [r for r in results if r.status == "valid" and r.key is not None]
    domains = {r.key[1] for r in candidates if r.key and r.key[0] == "domain"}
    names = {
        r.columns["normalized_name"]
        for r in candidates
        if r.key and r.key[0] == "name" and r.columns
    }

    existing: set[tuple[str, str]] = set()
    if domains:
        found = await session.scalars(
            select(Organization.normalized_domain).where(
                Organization.workspace_id == workspace_id,
                Organization.normalized_domain.in_(domains),
            )
        )
        existing |= {("domain", d) for d in found if d}
        inherited = await session.scalars(
            select(OrganizationDomainAlias.domain).where(
                OrganizationDomainAlias.workspace_id == workspace_id,
                OrganizationDomainAlias.domain.in_(domains),
            )
        )
        existing |= {("domain", d) for d in inherited}
    if names:
        pairs = await session.execute(
            select(Organization.normalized_name, Organization.city).where(
                Organization.workspace_id == workspace_id,
                Organization.normalized_name.in_(names),
            )
        )
        existing |= {("name", f"{n}|{(c or '').casefold()}") for n, c in pairs}

    seen: dict[tuple[str, str], int] = {}
    for r in candidates:
        key = r.key
        if key is None:
            continue
        if key in existing:
            r.status, r.message = "exists", "Already in this workspace."
        elif key in seen:
            r.status, r.message = "exists", f"Same as row {seen[key]} in this file."
        else:
            seen[key] = r.row

    fresh = [r for r in candidates if r.status == "valid" and r.columns is not None]
    if fresh:
        index = await DuplicateIndex.load(session, workspace_id, duplicate_config)
        for r in fresh:
            assert r.columns is not None
            r.duplicates = index.find(Probe.from_columns(r.columns))
    return results


ProgressFn = Callable[[int], Awaitable[None]]


async def run_import(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    rows: list[tuple[int, dict[str, str]]],
    region: str,
    progress: ProgressFn | None = None,
    duplicate_config: DuplicateConfig | None = None,
) -> dict[str, Any]:
    """Insert every valid, new row. Safe to re-run: the second run inserts nothing."""
    results = await analyze(session, workspace_id, rows, region, duplicate_config)
    created_ids: list[str] = []
    total = len(results)

    for index, result in enumerate(results, start=1):
        if result.status == "valid" and result.columns is not None:
            org = Organization(workspace_id=workspace_id, **result.columns)
            try:
                async with session.begin_nested():
                    session.add(org)
                    await session.flush()
            except IntegrityError:
                result.status, result.message = "exists", "Already in this workspace."
            else:
                result.status = "imported"
                created_ids.append(str(org.id))
        if index % BATCH_SIZE == 0 or index == total:
            await session.commit()
            for org_id in created_ids:
                await dispatcher.publish(
                    ORGANIZATION_CREATED,
                    {"organization_id": org_id, "workspace_id": str(workspace_id)},
                )
            created_ids.clear()
            if progress is not None:
                await progress(index * 100 // total)

    return {
        "total": total,
        "imported": sum(r.status == "imported" for r in results),
        "existing": sum(r.status == "exists" for r in results),
        "invalid": sum(r.status == "invalid" for r in results),
        "possible_duplicates": sum(bool(r.duplicates) for r in results if r.status == "imported"),
        "warnings": [
            {
                "row": r.row,
                "message": "Possible duplicate of "
                + "; ".join(f"{m.organization_name} ({m.score}%)" for m in r.duplicates)
                + ".",
            }
            for r in results
            if r.status == "imported" and r.duplicates
        ],
        "errors": [
            {"row": r.row, "status": r.status, "message": r.message, "data": r.data}
            for r in results
            if r.status in ("invalid", "exists")
        ],
    }


def _safe_cell(value: str) -> str:
    """Stop spreadsheet apps from running a cell as a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def template_csv() -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(FIELDS)
    writer.writerow(TEMPLATE_EXAMPLE)
    return out.getvalue()


def errors_csv(errors: list[dict[str, Any]]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["row", "status", "reason", *FIELDS])
    for error in errors:
        data = error.get("data") or {}
        writer.writerow(
            [
                error["row"],
                error["status"],
                _safe_cell(error.get("message") or ""),
                *[_safe_cell(str(data.get(field, ""))) for field in FIELDS],
            ]
        )
    return out.getvalue()
