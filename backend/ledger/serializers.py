from httpcore2 import Response
from rest_framework import serializers
from .models import AuditEvent, Discrepancy, LedgerEntry, ReconciliationRun


class LedgerEntrySerializer(serializers.ModelSerializer):
    class Meta:
        model = LedgerEntry
        fields = [
            "id",
            "source",
            "external_id",
            "reference_id",
            "amount",
            "fee",
            "currency",
            "direction",
            "status",
            "transaction_date",
            "raw_payload",
            "ingested_at",
        ]
        read_only_fields = fields


class ReconciliationRunSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReconciliationRun
        fields = [
            "id",
            "status",
            "window_start",
            "window_end",
            "total_internal_entries",
            "total_external_entries",
            "matched_count",
            "discrepancy_count",
            "total_variance_amount",
            "triggered_by",
            "error_message",
            "started_at",
            "completed_at",
        ]
        read_only_fields = fields


class AuditEventSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditEvent
        fields = [
            "id",
            "discrepancy",
            "actor_type",
            "actor_id",
            "action",
            "previous_status",
            "new_status",
            "rationale",
            "metadata",
            "created_at",
        ]
        read_only_fields = fields


class DiscrepancySerializer(serializers.ModelSerializer):
    internal_entry = LedgerEntrySerializer(read_only=True)
    external_entry = LedgerEntrySerializer(read_only=True)
    audit_events = AuditEventSerializer(many=True, read_only=True)

    class Meta:
        model = Discrepancy
        fields = [
            "id",
            "run",
            "internal_entry",
            "external_entry",
            "discrepancy_type",
            "severity",
            "status",
            "expected_amount",
            "actual_amount",
            "variance_amount",
            "currency",
            "langgraph_thread_id",
            "ai_summary",
            "proposed_action",
            "resolution_notes",
            "resolved_by",
            "created_at",
            "updated_at",
            "resolved_at",
            "audit_events",
        ]
        read_only_fields = fields


class LedgerCSVUploadSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=LedgerEntry.Source.choices)
    file = serializers.FileField()
