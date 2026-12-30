from django.contrib import admin

# Register your models here.

from django.contrib import admin
from .models import AuditEvent, Discrepancy, LedgerEntry, ReconciliationRun


@admin.register(LedgerEntry)
class LedgerEntryAdmin(admin.ModelAdmin):
    list_display = (
        "external_id",
        "source",
        "reference_id",
        "direction",
        "amount",
        "fee",
        "currency",
        "status",
        "transaction_date",
    )
    list_filter = ("source", "direction", "status", "currency")
    search_fields = ("external_id", "reference_id")
    readonly_fields = ("id", "ingested_at")


@admin.register(ReconciliationRun)
class ReconciliationRunAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "status",
        "matched_count",
        "discrepancy_count",
        "total_variance_amount",
        "triggered_by",
        "started_at",
        "completed_at",
    )
    list_filter = ("status",)
    readonly_fields = ("id", "started_at")


@admin.register(Discrepancy)
class DiscrepancyAdmin(admin.ModelAdmin):
    list_display = (
        "discrepancy_type",
        "severity",
        "status",
        "variance_amount",
        "currency",
        "run",
        "created_at",
    )
    list_filter = ("discrepancy_type", "severity", "status")
    search_fields = ("langgraph_thread_id", "resolved_by")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    list_display = (
        "action",
        "actor_type",
        "actor_id",
        "discrepancy",
        "previous_status",
        "new_status",
        "created_at",
    )
    list_filter = ("actor_type", "action")
    search_fields = ("actor_id", "rationale")
    readonly_fields = (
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
    )

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

