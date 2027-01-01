from django.urls import path

from .views import (
    DiscrepancyDetailView,
    DiscrepancyListView,
    LedgerCSVUploadView,
    LedgerEntryListView,
    ReconciliationRunListView,
)

urlpatterns = [
    path("upload/", LedgerCSVUploadView.as_view(), name="ledger-upload"),
    path("entries/", LedgerEntryListView.as_view(), name="ledger-entries"),
    path("runs/", ReconciliationRunListView.as_view(), name="ledger-runs"),
    path("discrepancies/", DiscrepancyListView.as_view(), name="ledger-discrepancies"),
    path("discrepancies/<uuid:pk>/", DiscrepancyDetailView.as_view(), name="ledger-discrepancy-detail"),
]
