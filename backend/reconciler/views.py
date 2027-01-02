from typing import Any, cast

from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.views import APIView

from ledger.models import ReconciliationRun
from ledger.serializers import ReconciliationRunSerializer

from .engine import run_reconciliation
from .serializers import TriggerReconciliationSerializer


class ReconciliationRunTriggerView(APIView):
    """Trigger a new deterministic reconciliation batch."""

    def post(self, request):
        serializer = TriggerReconciliationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        validated = cast(dict[str, Any], serializer.validated_data)
        run = run_reconciliation(
            window_start=validated.get("window_start"),
            window_end=validated.get("window_end"),
            triggered_by=validated.get("triggered_by", "api_operator"),
        )
        return Response(
            ReconciliationRunSerializer(run).data,
            status=status.HTTP_201_CREATED,
        )


class ReconciliationRunDetailView(generics.RetrieveAPIView):
    queryset = ReconciliationRun.objects.all()
    serializer_class = ReconciliationRunSerializer
