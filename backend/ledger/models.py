from django.db import models

# Create your models here.
import uuid
from decimal import Decimal
from django.db import models


class LedgerEntry(models.Model):
    class Source(models.TextChoices):
        INTERNAL = "INTERNAL", "Internal Ledger"
        EXTERNAL = "EXTERNAL", "External Bank / Gateway"

    class Direction(models.TextChoices):
        CREDIT = "CREDIT", "Credit (Inflow)"
        DEBIT = "DEBIT", "Debit (Outflow)"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SETTLED = "SETTLED", "Settled"
        FAILED = "FAILED", "Failed"
        REVERSED = "REVERSED", "Reversed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=16, choices=Source.choices)
    external_id = models.CharField(
        max_length=128,
        help_text="Unique transaction ID from the originating system.",
    )
    reference_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
        help_text="Shared cross-system key (e.g., order_id or payment_intent_id) used for matching.",
    )
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    fee = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    currency = models.CharField(max_length=3, default="USD")
    direction = models.CharField(max_length=10, choices=Direction.choices)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.SETTLED,
    )
    transaction_date = models.DateTimeField(db_index=True)
    raw_payload = models.JSONField(default=dict, blank=True)
    ingested_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "external_id"],
                name="unique_ledger_source_external_id",
            )
        ]
        indexes = [
            models.Index(fields=["source", "reference_id"]),
            models.Index(fields=["source", "transaction_date"]),
        ]
        ordering = ["-transaction_date"]

    def __str__(self) -> str:
        return f"[{self.source}] {self.external_id} | {self.currency} {self.amount}"

class ReconciliationRun(models.Model):
    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        RUNNING = "RUNNING", "Running"
        COMPLETED = "COMPLETED", "Completed"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PENDING,
    )
    window_start = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional start of the transaction date window reconciled.",
    )
    window_end = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Optional end of the transaction date window reconciled.",
    )
    total_internal_entries = models.PositiveIntegerField(default=0)
    total_external_entries = models.PositiveIntegerField(default=0)
    matched_count = models.PositiveIntegerField(default=0)
    discrepancy_count = models.PositiveIntegerField(default=0)
    total_variance_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Total absolute monetary variance flagged in this run.",
    )
    triggered_by = models.CharField(max_length=128, default="system")
    error_message = models.TextField(blank=True)
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"Run {str(self.id)[:8]} [{self.status}] — {self.discrepancy_count} discrepancies"

class Discrepancy(models.Model):
    class DiscrepancyType(models.TextChoices):
        MISSING_IN_BANK = "MISSING_IN_BANK", "Missing in Bank / Gateway"
        MISSING_IN_INTERNAL = "MISSING_IN_INTERNAL", "Missing in Internal Ledger"
        AMOUNT_MISMATCH = "AMOUNT_MISMATCH", "Amount Mismatch"
        FEE_VARIANCE = "FEE_VARIANCE", "Fee Variance"
        DUPLICATE_CHARGE = "DUPLICATE_CHARGE", "Duplicate Charge"
        TIMING_LAG = "TIMING_LAG", "Settlement Timing Lag"

    class Severity(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        INVESTIGATING = "INVESTIGATING", "Investigating"
        AWAITING_APPROVAL = "AWAITING_APPROVAL", "Awaiting Human Approval"
        RESOLVED = "RESOLVED", "Resolved"
        REJECTED = "REJECTED", "Rejected"
        ESCALATED = "ESCALATED", "Escalated"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(
        ReconciliationRun,
        on_delete=models.CASCADE,
        related_name="discrepancies",
    )
    internal_entry = models.ForeignKey(
        LedgerEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="internal_discrepancies",
    )
    external_entry = models.ForeignKey(
        LedgerEntry,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="external_discrepancies",
    )

    # Classification & lifecycle
    discrepancy_type = models.CharField(
        max_length=32,
        choices=DiscrepancyType.choices,
        db_index=True,
    )
    severity = models.CharField(
        max_length=16,
        choices=Severity.choices,
        default=Severity.MEDIUM,
    )
    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )

    # Deterministic math fields (populated only by reconciler, never LLM)
    expected_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    actual_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    variance_amount = models.DecimalField(
        max_digits=14,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    currency = models.CharField(max_length=3, default="USD")

    # LangGraph workflow & human-in-the-loop fields
    langgraph_thread_id = models.CharField(
        max_length=128,
        blank=True,
        db_index=True,
        help_text="Checkpoint thread ID used by LangGraph PostgresSaver to pause and resume.",
    )
    ai_summary = models.TextField(
        blank=True,
        help_text="Evidence summary produced by the LangGraph investigator.",
    )
    proposed_action = models.TextField(
        blank=True,
        help_text="Drafted dispute memo or recommended resolution awaiting human sign-off.",
    )
    resolution_notes = models.TextField(
        blank=True,
        help_text="Final notes recorded by the human operator upon decision.",
    )
    resolved_by = models.CharField(max_length=128, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["status", "severity"]),
            models.Index(fields=["run", "discrepancy_type"]),
        ]
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"[{self.discrepancy_type}] {self.currency} {self.variance_amount} ({self.status})"

class AuditEvent(models.Model):
    class ActorType(models.TextChoices):
        SYSTEM = "SYSTEM", "Deterministic System"
        AGENT = "AGENT", "LangGraph AI Agent"
        HUMAN = "HUMAN", "Human Operator"

    class Action(models.TextChoices):
        DISCREPANCY_CREATED = "DISCREPANCY_CREATED", "Discrepancy Flagged"
        INVESTIGATION_STARTED = "INVESTIGATION_STARTED", "AI Investigation Started"
        EVIDENCE_GATHERED = "EVIDENCE_GATHERED", "Evidence Gathered"
        DRAFT_CREATED = "DRAFT_CREATED", "Resolution Drafted"
        APPROVAL_REQUESTED = "APPROVAL_REQUESTED", "Paused for Human Approval"
        HUMAN_APPROVED = "HUMAN_APPROVED", "Approved by Operator"
        HUMAN_REJECTED = "HUMAN_REJECTED", "Rejected by Operator"
        HUMAN_ESCALATED = "HUMAN_ESCALATED", "Escalated by Operator"
        DISCREPANCY_RESOLVED = "DISCREPANCY_RESOLVED", "Discrepancy Resolved"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    discrepancy = models.ForeignKey(
        Discrepancy,
        on_delete=models.CASCADE,
        related_name="audit_events",
    )
    actor_type = models.CharField(max_length=16, choices=ActorType.choices)
    actor_id = models.CharField(
        max_length=128,
        help_text="System module, LangGraph node name, or human operator identifier.",
    )
    action = models.CharField(
        max_length=32,
        choices=Action.choices,
        db_index=True,
    )
    previous_status = models.CharField(max_length=24, blank=True)
    new_status = models.CharField(max_length=24, blank=True)
    rationale = models.TextField(
        blank=True,
        help_text="Explanation or justification for this action.",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured snapshot of evidence, rules triggered, or decision details.",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["discrepancy", "created_at"]),
        ]
        ordering = ["created_at"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("AuditEvent records are immutable and cannot be updated.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("AuditEvent records are immutable and cannot be deleted.")

    def __str__(self) -> str:
        return f"[{self.actor_type}] {self.action} on {str(self.discrepancy_id)[:8]}"
