from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, cast

import pytest
from rest_framework.test import APIClient

from ledger.models import AuditEvent, Discrepancy, LedgerEntry
from reconciler.engine import run_reconciliation

BASE_TIME = datetime(2027, 1, 1, 9, 0, 0, tzinfo=timezone.utc)


def _create_entry(
    *,
    source: str,
    external_id: str,
    reference_id: str,
    amount: str,
    fee: str = "3.20",
    tx_date: datetime = BASE_TIME,
) -> LedgerEntry:
    return LedgerEntry.objects.create(
        source=source,
        external_id=external_id,
        reference_id=reference_id,
        amount=Decimal(amount),
        fee=Decimal(fee),
        currency="USD",
        direction=LedgerEntry.Direction.CREDIT,
        status=LedgerEntry.Status.SETTLED,
        transaction_date=tx_date,
    )


@pytest.mark.django_db
def test_reconciler_catches_all_six_anomaly_types_and_logs_audit_events():
    # 1. Clean match
    _create_entry(source="INTERNAL", external_id="INT-1", reference_id="ORD-1", amount="100.00")
    _create_entry(source="EXTERNAL", external_id="BNK-1", reference_id="ORD-1", amount="100.00")

    # 2. MISSING_IN_BANK ($200.00 -> MEDIUM)
    _create_entry(source="INTERNAL", external_id="INT-2", reference_id="ORD-2", amount="200.00")

    # 3. MISSING_IN_INTERNAL ($1200.00 -> CRITICAL)
    _create_entry(source="EXTERNAL", external_id="BNK-3", reference_id="ORD-3", amount="1200.00")

    # 4. AMOUNT_MISMATCH (internal $100.00 vs bank $85.00 -> variance -$15.00 -> LOW)
    _create_entry(source="INTERNAL", external_id="INT-4", reference_id="ORD-4", amount="100.00")
    _create_entry(source="EXTERNAL", external_id="BNK-4", reference_id="ORD-4", amount="85.00")

    # 5. FEE_VARIANCE (fee $3.20 vs $5.20 -> variance +$2.00 -> LOW)
    _create_entry(source="INTERNAL", external_id="INT-5", reference_id="ORD-5", amount="100.00", fee="3.20")
    _create_entry(source="EXTERNAL", external_id="BNK-5", reference_id="ORD-5", amount="100.00", fee="5.20")

    # 6. DUPLICATE_CHARGE (1 internal, 2 external -> primary matches, 2nd flagged as HIGH)
    _create_entry(source="INTERNAL", external_id="INT-6", reference_id="ORD-6", amount="499.00")
    _create_entry(source="EXTERNAL", external_id="BNK-6A", reference_id="ORD-6", amount="499.00")
    _create_entry(source="EXTERNAL", external_id="BNK-6B", reference_id="ORD-6", amount="499.00")

    # 7. TIMING_LAG (settled 3 days later -> LOW, $0.00 variance)
    _create_entry(source="INTERNAL", external_id="INT-7", reference_id="ORD-7", amount="75.00", tx_date=BASE_TIME)
    _create_entry(
        source="EXTERNAL",
        external_id="BNK-7",
        reference_id="ORD-7",
        amount="75.00",
        tx_date=BASE_TIME + timedelta(days=3),
    )

    run = run_reconciliation(triggered_by="pytest")

    # 2 clean matches (ORD-1 + primary of ORD-6) and 6 typed discrepancies
    assert run.matched_count == 2
    assert run.discrepancy_count == 6
    # Absolute sum: 200 + 1200 + 15 + 2 + 499 + 0 = 1916.00
    assert run.total_variance_amount == Decimal("1916.00")

    discrepancies = list(Discrepancy.objects.filter(run=run))
    type_counts = Counter(d.discrepancy_type for d in discrepancies)
    assert type_counts == {
        Discrepancy.DiscrepancyType.MISSING_IN_BANK: 1,
        Discrepancy.DiscrepancyType.MISSING_IN_INTERNAL: 1,
        Discrepancy.DiscrepancyType.AMOUNT_MISMATCH: 1,
        Discrepancy.DiscrepancyType.FEE_VARIANCE: 1,
        Discrepancy.DiscrepancyType.DUPLICATE_CHARGE: 1,
        Discrepancy.DiscrepancyType.TIMING_LAG: 1,
    }

    # Verify severity floor on DUPLICATE_CHARGE and CRITICAL threshold on MISSING_IN_INTERNAL
    by_type = {d.discrepancy_type: d for d in discrepancies}
    assert by_type[Discrepancy.DiscrepancyType.DUPLICATE_CHARGE].severity == Discrepancy.Severity.HIGH
    assert by_type[Discrepancy.DiscrepancyType.MISSING_IN_INTERNAL].severity == Discrepancy.Severity.CRITICAL
    assert by_type[Discrepancy.DiscrepancyType.TIMING_LAG].severity == Discrepancy.Severity.LOW

    # Every discrepancy must have an initial SYSTEM AuditEvent
    assert (
        AuditEvent.objects.filter(
            discrepancy__run=run,
            actor_type=AuditEvent.ActorType.SYSTEM,
            action=AuditEvent.Action.DISCREPANCY_CREATED,
        ).count()
        == 6
    )


@pytest.mark.django_db
def test_reconciler_trigger_api_endpoint():
    _create_entry(source="INTERNAL", external_id="INT-API-1", reference_id="ORD-API-1", amount="50.00")
    _create_entry(source="EXTERNAL", external_id="BNK-API-1", reference_id="ORD-API-1", amount="50.00")

    client = APIClient()
    resp = cast(
        Any,
        client.post(
            "/api/reconciler/runs/",
            {"triggered_by": "pytest_api"},
            format="json",
        ),
    )

    assert resp.status_code == 201
    assert resp.data["status"] == "COMPLETED"
    assert resp.data["matched_count"] == 1
    assert resp.data["discrepancy_count"] == 0
    assert resp.data["total_variance_amount"] == "0.00"
