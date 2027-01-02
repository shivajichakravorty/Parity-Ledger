from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, cast

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from ledger.models import AuditEvent, Discrepancy, LedgerEntry, ReconciliationRun
from ledger.services import ingest_entries, log_audit_event

SAMPLE_CSV = (
    "external_id,reference_id,amount,fee,currency,direction,status,transaction_date,description\n"
    "BNK-1001,ORD-1001,100.00,3.20,USD,CREDIT,SETTLED,2027-01-01T10:00:00Z,Order 1\n"
    "BNK-1002,ORD-1002,250.50,7.56,USD,CREDIT,SETTLED,2027-01-01T11:00:00Z,Order 2\n"
)

MUTATED_CSV = (
    "external_id,reference_id,amount,fee,currency,direction,status,transaction_date,description\n"
    "BNK-1001,ORD-1001,999.99,3.20,USD,CREDIT,SETTLED,2027-01-01T10:00:00Z,Tampered Order 1\n"
)


@pytest.mark.django_db
def test_csv_upload_is_idempotent():
    client = APIClient()

    first_file = SimpleUploadedFile(
        "bank.csv", SAMPLE_CSV.encode("utf-8"), content_type="text/csv"
    )
    resp1 = cast(
        Any,
        client.post(
            "/api/ledger/upload/",
            {"source": "EXTERNAL", "file": first_file},
            format="multipart",
        ),
    )
    assert resp1.status_code == 201
    assert resp1.data["inserted_count"] == 2
    assert resp1.data["skipped_count"] == 0
    assert resp1.data["conflict_count"] == 0

    second_file = SimpleUploadedFile(
        "bank.csv", SAMPLE_CSV.encode("utf-8"), content_type="text/csv"
    )
    resp2 = cast(
        Any,
        client.post(
            "/api/ledger/upload/",
            {"source": "EXTERNAL", "file": second_file},
            format="multipart",
        ),
    )
    assert resp2.status_code == 200
    assert resp2.data["inserted_count"] == 0
    assert resp2.data["skipped_count"] == 2
    assert resp2.data["conflict_count"] == 0
    assert LedgerEntry.objects.count() == 2


@pytest.mark.django_db
def test_csv_upload_flags_fingerprint_conflict_without_overwriting():
    client = APIClient()

    first_file = SimpleUploadedFile(
        "bank.csv", SAMPLE_CSV.encode("utf-8"), content_type="text/csv"
    )
    client.post(
        "/api/ledger/upload/",
        {"source": "EXTERNAL", "file": first_file},
        format="multipart",
    )

    mutated_file = SimpleUploadedFile(
        "bank_mutated.csv", MUTATED_CSV.encode("utf-8"), content_type="text/csv"
    )
    resp = cast(
        Any,
        client.post(
            "/api/ledger/upload/",
            {"source": "EXTERNAL", "file": mutated_file},
            format="multipart",
        ),
    )

    assert resp.status_code == 409
    assert resp.data["inserted_count"] == 0
    assert resp.data["conflict_count"] == 1
    assert resp.data["conflicts"][0]["external_id"] == "BNK-1001"
    assert resp.data["conflicts"][0]["diff"]["amount"] == {
        "existing": "100.00",
        "incoming": "999.99",
    }

    # Historical record must remain untouched
    entry = LedgerEntry.objects.get(source="EXTERNAL", external_id="BNK-1001")
    assert entry.amount == Decimal("100.00")


@pytest.mark.django_db
def test_audit_event_is_strictly_immutable():
    run = ReconciliationRun.objects.create(triggered_by="pytest")
    discrepancy = Discrepancy.objects.create(
        run=run,
        discrepancy_type=Discrepancy.DiscrepancyType.MISSING_IN_BANK,
        expected_amount=Decimal("50.00"),
        actual_amount=Decimal("0.00"),
        variance_amount=Decimal("50.00"),
    )
    event = log_audit_event(
        discrepancy=discrepancy,
        actor_type=AuditEvent.ActorType.SYSTEM,
        actor_id="pytest",
        action=AuditEvent.Action.DISCREPANCY_CREATED,
        new_status=Discrepancy.Status.OPEN,
        rationale="Initial flag",
    )

    event.rationale = "Attempted tamper"
    with pytest.raises(ValueError, match="immutable"):
        event.save()

    with pytest.raises(ValueError, match="immutable"):
        event.delete()


@pytest.mark.django_db
def test_utf8_bom_and_in_batch_duplicate_handling():
    rows = [
        {
            "external_id": "INT-1",
            "reference_id": "ORD-1",
            "amount": "50.00",
            "fee": "1.75",
            "currency": "USD",
            "direction": "CREDIT",
            "status": "SETTLED",
            "transaction_date": datetime(
                2027, 1, 1, 10, 0, tzinfo=timezone.utc
            ).isoformat(),
        },
        # Exact duplicate inside the same batch
        {
            "external_id": "INT-1",
            "reference_id": "ORD-1",
            "amount": "50.00",
            "fee": "1.75",
            "currency": "USD",
            "direction": "CREDIT",
            "status": "SETTLED",
            "transaction_date": datetime(
                2027, 1, 1, 10, 0, tzinfo=timezone.utc
            ).isoformat(),
        },
    ]
    result = ingest_entries(rows, source="INTERNAL")
    assert result.inserted_count == 1
    assert result.skipped_count == 1
    assert result.conflicts == []
