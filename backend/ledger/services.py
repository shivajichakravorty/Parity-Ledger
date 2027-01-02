import csv
import io
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, TextIO

from django.db import transaction
from django.utils.dateparse import parse_datetime

from .models import AuditEvent, Discrepancy, LedgerEntry


@dataclass
class IngestionResult:
    source: str
    total_rows: int = 0
    inserted_count: int = 0
    skipped_count: int = 0
    conflicts: list[dict[str, Any]] = field(default_factory=list)

    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "total_rows": self.total_rows,
            "inserted_count": self.inserted_count,
            "skipped_count": self.skipped_count,
            "conflict_count": len(self.conflicts),
            "conflicts": self.conflicts,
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

FINGERPRINT_FIELDS = (
    "reference_id",
    "amount",
    "fee",
    "currency",
    "direction",
    "status",
    "transaction_date",
)


def _entry_fingerprint(entry: LedgerEntry) -> dict[str, Any]:
    return {field_name: getattr(entry, field_name) for field_name in FINGERPRINT_FIELDS}


def _diff_fingerprints(
    existing: dict[str, Any], incoming: dict[str, Any]
) -> dict[str, dict[str, str]]:
    """Return a field-by-field diff for any financial field that changed."""
    diff: dict[str, dict[str, str]] = {}
    for field_name in FINGERPRINT_FIELDS:
        if existing[field_name] != incoming[field_name]:
            diff[field_name] = {
                "existing": str(existing[field_name]),
                "incoming": str(incoming[field_name]),
            }
    return diff

def ingest_entries(rows: Iterable[dict], source: str) -> IngestionResult:
    """
    Idempotently ingest an iterable of transaction dicts for a given source.
    - Exact repeats of (source, external_id) are skipped cleanly.
    - Mutated repeats (same external_id, different financial fields) are flagged in
      `conflicts` without overwriting historical ledger records.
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

        # Check for duplicates or conflicting edits inside the same upload
        if entry.external_id in parsed_by_external_id:
            diff = _diff_fingerprints(
                _entry_fingerprint(parsed_by_external_id[entry.external_id]),
                _entry_fingerprint(entry),
            )
            if diff:
                result.conflicts.append(
                    {
                        "external_id": entry.external_id,
                        "reason": "Conflicting duplicate external_id within the same upload",
                        "diff": diff,
                    }
                )
            else:
                result.skipped_count += 1
            continue

        parsed_by_external_id[entry.external_id] = entry

    if not parsed_by_external_id:
        return result

    with transaction.atomic():
        # Single SELECT fetching only external_id + fingerprint fields
        existing_entries = LedgerEntry.objects.filter(
            source=normalized_source,
            external_id__in=parsed_by_external_id.keys(),
        ).only("external_id", *FINGERPRINT_FIELDS)

        existing_by_id = {obj.external_id: obj for obj in existing_entries}
        new_entries: list[LedgerEntry] = []

        for ext_id, incoming_entry in parsed_by_external_id.items():
            existing_entry = existing_by_id.get(ext_id)
            if existing_entry is None:
                new_entries.append(incoming_entry)
                continue

            diff = _diff_fingerprints(
                _entry_fingerprint(existing_entry),
                _entry_fingerprint(incoming_entry),
            )
            if diff:
                result.conflicts.append(
                    {
                        "external_id": ext_id,
                        "reason": "Existing ledger entry has different financial values; submit an adjustment entry with a new external_id instead",
                        "diff": diff,
                    }
                )
            else:
                result.skipped_count += 1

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

