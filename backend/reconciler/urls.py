from django.urls import path

from .views import ReconciliationRunDetailView, ReconciliationRunTriggerView

urlpatterns = [
    path("runs/", ReconciliationRunTriggerView.as_view(), name="reconciler-run-trigger"),
    path("runs/<uuid:pk>/", ReconciliationRunDetailView.as_view(), name="reconciler-run-detail"),
]
