import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable, TextIO

from django.db import transaction
from django.utils.dateparse import parse_datetime

from .models import AuditEvent, Discrepancy, LedgerEntry


@dataclass
class IngestionResult:
    source: str
    total_rows: int = 0
    inserted_count: int = 0
    skipped_count: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "total_rows": self.total_rows,
            "inserted_count": self.inserted_count,
            "skipped_count": self.skipped_count,
            "error_count": len(self.errors),
            "errors": self.errors,
        }


def _parse_decimal(value: str, field_name: str) -> Decimal:
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValueError(f"Invalid decimal for '{field_name}': {value!r}") from exc


def _parse_timestamp(value: str) -> datetime:
    dt = parse_datetime(str(value).strip())
    if dt is None:
        raise ValueError(f"Invalid ISO-8601 timestamp for 'transaction_date': {value!r}")
    return dt


def _parse_row(row: dict, source: str, row_num: int) -> LedgerEntry:
    """Validate and convert a raw dict/CSV row into an unsaved LedgerEntry."""
    external_id = str(row.get("external_id", "")).strip()
    if not external_id:
        raise ValueError(f"Row {row_num}: missing required 'external_id'")

    direction = str(row.get("direction", "")).strip().upper()
    if direction not in LedgerEntry.Direction.values:
        raise ValueError(f"Row {row_num}: invalid direction {direction!r}")

    status = str(row.get("status", LedgerEntry.Status.SETTLED)).strip().upper()
    if status not in LedgerEntry.Status.values:
        raise ValueError(f"Row {row_num}: invalid status {status!r}")

    amount = _parse_decimal(row.get("amount", ""), "amount")
    fee = _parse_decimal(row.get("fee", "0.00"), "fee")
    tx_date = _parse_timestamp(row.get("transaction_date", ""))

    return LedgerEntry(
        source=source,
        external_id=external_id,
        reference_id=str(row.get("reference_id", "")).strip(),
        amount=amount,
        fee=fee,
        currency=str(row.get("currency", "USD")).strip().upper()[:3],
        direction=direction,
        status=status,
        transaction_date=tx_date,
        raw_payload=dict(row),
    )

def ingest_entries(rows: Iterable[dict], source: str) -> IngestionResult:
    """
    Idempotently ingest an iterable of transaction dicts for a given source.
    Re-submitting existing (source, external_id) rows skips them cleanly with zero duplicates.
    """
    normalized_source = str(source).strip().upper()
    if normalized_source not in LedgerEntry.Source.values:
        raise ValueError(f"Invalid source {source!r}. Expected one of {LedgerEntry.Source.values}.")

    result = IngestionResult(source=normalized_source)
    parsed_by_external_id: dict[str, LedgerEntry] = {}

    for row_num, raw_row in enumerate(rows, start=1):
        result.total_rows += 1
        try:
            entry = _parse_row(raw_row, normalized_source, row_num)
        except ValueError as exc:
            result.errors.append(str(exc))
            continue

        # Deduplicate duplicates that appear inside the exact same upload
        if entry.external_id in parsed_by_external_id:
            result.skipped_count += 1
            continue

        parsed_by_external_id[entry.external_id] = entry

    if not parsed_by_external_id:
        return result

    with transaction.atomic():
        # Single SELECT to find which external_ids already exist in Postgres
        existing_ids = set(
            LedgerEntry.objects.filter(
                source=normalized_source,
                external_id__in=parsed_by_external_id.keys(),
            ).values_list("external_id", flat=True)
        )

        new_entries = [
            entry
            for ext_id, entry in parsed_by_external_id.items()
            if ext_id not in existing_ids
        ]

        result.skipped_count += len(existing_ids)

        if new_entries:
            # ignore_conflicts=True protects against concurrent upload race conditions
            LedgerEntry.objects.bulk_create(new_entries, ignore_conflicts=True)
            result.inserted_count = len(new_entries)

    return result


def ingest_csv_file(file_obj: TextIO | bytes, source: str) -> IngestionResult:
    """Read a CSV file-like object or bytes and ingest all rows idempotently."""
    if isinstance(file_obj, bytes):
        text_stream: TextIO = io.StringIO(file_obj.decode("utf-8-sig"))
    elif hasattr(file_obj, "read"):
        raw = file_obj.read()
        if isinstance(raw, bytes):
            text_stream = io.StringIO(raw.decode("utf-8-sig"))
        else:
            text_stream = io.StringIO(raw.lstrip("\ufeff"))
    else:
        raise TypeError("file_obj must be bytes or a readable file-like object.")

    reader = csv.DictReader(text_stream)
    return ingest_entries(reader, source=source)


def log_audit_event(
    *,
    discrepancy: Discrepancy,
    actor_type: str,
    actor_id: str,
    action: str,
    previous_status: str = "",
    new_status: str = "",
    rationale: str = "",
    metadata: dict | None = None,
) -> AuditEvent:
    """Append a new immutable AuditEvent to a Discrepancy's timeline."""
    return AuditEvent.objects.create(
        discrepancy=discrepancy,
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        previous_status=previous_status,
        new_status=new_status,
        rationale=rationale,
        metadata=metadata or {},
    )

