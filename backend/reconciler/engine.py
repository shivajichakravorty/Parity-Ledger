from collections import defaultdict
from datetime import datetime
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from ledger.models import AuditEvent, Discrepancy, LedgerEntry, ReconciliationRun
from ledger.services import log_audit_event

from .rules import DEFAULT_RULES, ReconciliationRules, classify_severity

ACTOR_ID = "reconciler_v1"
ZERO = Decimal("0.00")


def _record_discrepancy(
    *,
    run: ReconciliationRun,
    internal_entry: LedgerEntry | None,
    external_entry: LedgerEntry | None,
    discrepancy_type: str,
    expected_amount: Decimal,
    actual_amount: Decimal,
    variance_amount: Decimal,
    currency: str,
    rationale: str,
    rules: ReconciliationRules,
    extra_metadata: dict | None = None,
) -> Discrepancy:
    """Persist a typed Discrepancy and its initial immutable SYSTEM AuditEvent."""
    severity = classify_severity(discrepancy_type, variance_amount, rules)

    discrepancy = Discrepancy.objects.create(
        run=run,
        internal_entry=internal_entry,
        external_entry=external_entry,
        discrepancy_type=discrepancy_type,
        severity=severity,
        status=Discrepancy.Status.OPEN,
        expected_amount=expected_amount,
        actual_amount=actual_amount,
        variance_amount=variance_amount,
        currency=currency,
    )

    metadata = {
        "rules": rules.to_metadata(),
        "expected_amount": str(expected_amount),
        "actual_amount": str(actual_amount),
        "variance_amount": str(variance_amount),
        **(extra_metadata or {}),
    }

    log_audit_event(
        discrepancy=discrepancy,
        actor_type=AuditEvent.ActorType.SYSTEM,
        actor_id=ACTOR_ID,
        action=AuditEvent.Action.DISCREPANCY_CREATED,
        previous_status="",
        new_status=Discrepancy.Status.OPEN,
        rationale=rationale,
        metadata=metadata,
    )
    return discrepancy


def _evaluate_pair(
    *,
    run: ReconciliationRun,
    internal_entry: LedgerEntry,
    external_entry: LedgerEntry,
    rules: ReconciliationRules,
) -> Discrepancy | None:
    """
    Compare a matched (INTERNAL, EXTERNAL) pair sharing the same reference_id.
    Returns None if it's a clean match, or a created Discrepancy if an anomaly is found.
    """
    # 1. Check gross amount mismatch
    amount_variance = external_entry.amount - internal_entry.amount
    if abs(amount_variance) > rules.amount_tolerance:
        return _record_discrepancy(
            run=run,
            internal_entry=internal_entry,
            external_entry=external_entry,
            discrepancy_type=Discrepancy.DiscrepancyType.AMOUNT_MISMATCH,
            expected_amount=internal_entry.amount,
            actual_amount=external_entry.amount,
            variance_amount=amount_variance,
            currency=internal_entry.currency,
            rationale=(
                f"Gross amount mismatch on {internal_entry.reference_id}: "
                f"internal={internal_entry.amount}, bank={external_entry.amount} "
                f"(variance={amount_variance:+.2f})."
            ),
            rules=rules,
        )

    # 2. Check gateway fee variance
    fee_variance = external_entry.fee - internal_entry.fee
    if abs(fee_variance) > rules.fee_tolerance:
        return _record_discrepancy(
            run=run,
            internal_entry=internal_entry,
            external_entry=external_entry,
            discrepancy_type=Discrepancy.DiscrepancyType.FEE_VARIANCE,
            expected_amount=internal_entry.fee,
            actual_amount=external_entry.fee,
            variance_amount=fee_variance,
            currency=internal_entry.currency,
            rationale=(
                f"Gateway fee variance on {internal_entry.reference_id}: "
                f"expected fee={internal_entry.fee}, actual fee={external_entry.fee} "
                f"(variance={fee_variance:+.2f})."
            ),
            rules=rules,
        )

    # 3. Check settlement timing lag (T+N window)
    lag_seconds = abs(
        (external_entry.transaction_date - internal_entry.transaction_date).total_seconds()
    )
    lag_days = lag_seconds / 86400
    if lag_days > rules.max_settlement_lag_days:
        return _record_discrepancy(
            run=run,
            internal_entry=internal_entry,
            external_entry=external_entry,
            discrepancy_type=Discrepancy.DiscrepancyType.TIMING_LAG,
            expected_amount=internal_entry.amount,
            actual_amount=external_entry.amount,
            variance_amount=ZERO,
            currency=internal_entry.currency,
            rationale=(
                f"Settlement timing lag on {internal_entry.reference_id}: "
                f"settled {lag_days:.1f} days apart (threshold={rules.max_settlement_lag_days} days)."
            ),
            rules=rules,
            extra_metadata={"lag_days": round(lag_days, 2)},
        )

    # Clean match!
    return None


def run_reconciliation(
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    triggered_by: str = "system",
    rules: ReconciliationRules = DEFAULT_RULES,
) -> ReconciliationRun:
    """
    Execute a deterministic reconciliation batch across INTERNAL and EXTERNAL LedgerEntry rows.
    """
    run = ReconciliationRun.objects.create(
        status=ReconciliationRun.Status.RUNNING,
        window_start=window_start,
        window_end=window_end,
        triggered_by=triggered_by,
    )

    try:
        entries_qs = LedgerEntry.objects.all()
        if window_start is not None:
            entries_qs = entries_qs.filter(transaction_date__gte=window_start)
        if window_end is not None:
            entries_qs = entries_qs.filter(transaction_date__lte=window_end)

        internal_entries = list(
            entries_qs.filter(source=LedgerEntry.Source.INTERNAL).order_by(
                "transaction_date", "external_id"
            )
        )
        external_entries = list(
            entries_qs.filter(source=LedgerEntry.Source.EXTERNAL).order_by(
                "transaction_date", "external_id"
            )
        )

        internal_by_ref: dict[str, list[LedgerEntry]] = defaultdict(list)
        external_by_ref: dict[str, list[LedgerEntry]] = defaultdict(list)

        for entry in internal_entries:
            internal_by_ref[entry.reference_id].append(entry)
        for entry in external_entries:
            external_by_ref[entry.reference_id].append(entry)

        all_refs = sorted(set(internal_by_ref.keys()) | set(external_by_ref.keys()))

        matched_count = 0
        discrepancies: list[Discrepancy] = []

        with transaction.atomic():
            for ref_id in all_refs:
                int_list = internal_by_ref.get(ref_id, [])
                ext_list = external_by_ref.get(ref_id, [])

                # Case 1: Present internally, completely missing in bank statement
                if int_list and not ext_list:
                    for int_entry in int_list:
                        discrepancies.append(
                            _record_discrepancy(
                                run=run,
                                internal_entry=int_entry,
                                external_entry=None,
                                discrepancy_type=Discrepancy.DiscrepancyType.MISSING_IN_BANK,
                                expected_amount=int_entry.amount,
                                actual_amount=ZERO,
                                variance_amount=int_entry.amount,
                                currency=int_entry.currency,
                                rationale=(
                                    f"Internal entry {int_entry.external_id} ({ref_id}) "
                                    f"for {int_entry.currency} {int_entry.amount} has no matching bank settlement."
                                ),
                                rules=rules,
                            )
                        )
                    continue

                # Case 2: Present in bank statement, missing from internal ledger
                if ext_list and not int_list:
                    for ext_entry in ext_list:
                        discrepancies.append(
                            _record_discrepancy(
                                run=run,
                                internal_entry=None,
                                external_entry=ext_entry,
                                discrepancy_type=Discrepancy.DiscrepancyType.MISSING_IN_INTERNAL,
                                expected_amount=ZERO,
                                actual_amount=ext_entry.amount,
                                variance_amount=ext_entry.amount,
                                currency=ext_entry.currency,
                                rationale=(
                                    f"Bank entry {ext_entry.external_id} ({ref_id}) "
                                    f"for {ext_entry.currency} {ext_entry.amount} has no matching internal record."
                                ),
                                rules=rules,
                            )
                        )
                    continue

                # Case 3: Both sides exist — pair 1-to-1 first, then flag any surplus rows
                pair_count = min(len(int_list), len(ext_list))
                for idx in range(pair_count):
                    disc = _evaluate_pair(
                        run=run,
                        internal_entry=int_list[idx],
                        external_entry=ext_list[idx],
                        rules=rules,
                    )
                    if disc is None:
                        matched_count += 1
                    else:
                        discrepancies.append(disc)

                # Extra bank rows for the same reference_id -> DUPLICATE_CHARGE
                for extra_ext in ext_list[pair_count:]:
                    discrepancies.append(
                        _record_discrepancy(
                            run=run,
                            internal_entry=int_list[0],
                            external_entry=extra_ext,
                            discrepancy_type=Discrepancy.DiscrepancyType.DUPLICATE_CHARGE,
                            expected_amount=ZERO,
                            actual_amount=extra_ext.amount,
                            variance_amount=extra_ext.amount,
                            currency=extra_ext.currency,
                            rationale=(
                                f"Duplicate bank settlement {extra_ext.external_id} on {ref_id} "
                                f"for {extra_ext.currency} {extra_ext.amount}."
                            ),
                            rules=rules,
                        )
                    )

                # Extra internal rows without corresponding bank settlements -> MISSING_IN_BANK
                for extra_int in int_list[pair_count:]:
                    discrepancies.append(
                        _record_discrepancy(
                            run=run,
                            internal_entry=extra_int,
                            external_entry=None,
                            discrepancy_type=Discrepancy.DiscrepancyType.MISSING_IN_BANK,
                            expected_amount=extra_int.amount,
                            actual_amount=ZERO,
                            variance_amount=extra_int.amount,
                            currency=extra_int.currency,
                            rationale=(
                                f"Additional internal entry {extra_int.external_id} ({ref_id}) "
                                f"has no corresponding bank settlement."
                            ),
                            rules=rules,
                        )
                    )

            total_variance = sum(
                (abs(d.variance_amount) for d in discrepancies),
                start=ZERO,
            )

            run.total_internal_entries = len(internal_entries)
            run.total_external_entries = len(external_entries)
            run.matched_count = matched_count
            run.discrepancy_count = len(discrepancies)
            run.total_variance_amount = total_variance
            run.status = ReconciliationRun.Status.COMPLETED
            run.completed_at = timezone.now()
            run.save()

        return run

    except Exception as exc:
        run.status = ReconciliationRun.Status.FAILED
        run.error_message = str(exc)
        run.completed_at = timezone.now()
        run.save()
        raise
