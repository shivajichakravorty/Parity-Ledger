from dataclasses import dataclass
from decimal import Decimal

from ledger.models import Discrepancy


@dataclass(frozen=True)
class ReconciliationRules:
    """Deterministic tolerances and severity thresholds for matching."""

    amount_tolerance: Decimal = Decimal("0.00")
    fee_tolerance: Decimal = Decimal("0.05")
    max_settlement_lag_days: int = 2
    medium_severity_threshold: Decimal = Decimal("50.00")
    high_severity_threshold: Decimal = Decimal("500.00")
    critical_severity_threshold: Decimal = Decimal("1000.00")

    def to_metadata(self) -> dict[str, str | int]:
        return {
            "amount_tolerance": str(self.amount_tolerance),
            "fee_tolerance": str(self.fee_tolerance),
            "max_settlement_lag_days": self.max_settlement_lag_days,
        }


DEFAULT_RULES = ReconciliationRules()


def classify_severity(
    discrepancy_type: str,
    variance_amount: Decimal,
    rules: ReconciliationRules = DEFAULT_RULES,
) -> str:
    """
    Deterministically assign severity based on anomaly type and absolute monetary impact.
    """
    abs_variance = abs(variance_amount)

    # Money arrived intact, just late — SLA/informational unless escalated later
    if discrepancy_type == Discrepancy.DiscrepancyType.TIMING_LAG:
        return Discrepancy.Severity.LOW

    # Double-charging a customer carries immediate chargeback risk -> at least HIGH
    if discrepancy_type == Discrepancy.DiscrepancyType.DUPLICATE_CHARGE:
        if abs_variance >= rules.critical_severity_threshold:
            return Discrepancy.Severity.CRITICAL
        return Discrepancy.Severity.HIGH

    # Standard monetary variance tiers
    if abs_variance >= rules.critical_severity_threshold:
        return Discrepancy.Severity.CRITICAL
    if abs_variance >= rules.high_severity_threshold:
        return Discrepancy.Severity.HIGH
    if abs_variance >= rules.medium_severity_threshold:
        return Discrepancy.Severity.MEDIUM
    return Discrepancy.Severity.LOW
