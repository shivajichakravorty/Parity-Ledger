from django.shortcuts import render

# Create your views here.

from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Discrepancy, LedgerEntry, ReconciliationRun
from .serializers import (
    DiscrepancySerializer,
    LedgerCSVUploadSerializer,
    LedgerEntrySerializer,
    ReconciliationRunSerializer,
)
from .services import ingest_csv_file


class LedgerCSVUploadView(APIView):
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        serializer = LedgerCSVUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        validated_data = serializer.validated_data
        assert isinstance(validated_data, dict)

        source = validated_data["source"]
        uploaded_file = validated_data["file"]

        result = ingest_csv_file(uploaded_file, source=source)
        if result.inserted_count > 0:
            http_status = status.HTTP_201_CREATED
        elif result.conflicts:
            http_status = status.HTTP_409_CONFLICT
        else:
            http_status = status.HTTP_200_OK
        return Response(result.to_dict(), status=http_status)

        return Response(result.to_dict(), status=http_status)

class LedgerEntryListView(generics.ListAPIView):
    serializer_class = LedgerEntrySerializer

    def get_queryset(self):
        queryset = LedgerEntry.objects.all()
        source = self.request.GET.get("source")
        reference_id = self.request.GET.get("reference_id")
        entry_status = self.request.GET.get("status")

        if source:
            queryset = queryset.filter(source=source.upper())
        if reference_id:
            queryset = queryset.filter(reference_id=reference_id)
        if entry_status:
            queryset = queryset.filter(status=entry_status.upper())

        return queryset



class ReconciliationRunListView(generics.ListAPIView):
    queryset = ReconciliationRun.objects.all()
    serializer_class = ReconciliationRunSerializer


class DiscrepancyListView(generics.ListAPIView):
    serializer_class = DiscrepancySerializer

    def get_queryset(self):
        queryset = (
            Discrepancy.objects.select_related("run", "internal_entry", "external_entry")
            .prefetch_related("audit_events")
        )
        run_id = self.request.GET.get("run")
        disc_status = self.request.GET.get("status")
        severity = self.request.GET.get("severity")
        disc_type = self.request.GET.get("discrepancy_type")

        if run_id:
            queryset = queryset.filter(run_id=run_id)
        if disc_status:
            queryset = queryset.filter(status=disc_status.upper())
        if severity:
            queryset = queryset.filter(severity=severity.upper())
        if disc_type:
            queryset = queryset.filter(discrepancy_type=disc_type.upper())

        return queryset



class DiscrepancyDetailView(generics.RetrieveAPIView):
    queryset = (
        Discrepancy.objects.select_related("run", "internal_entry", "external_entry")
        .prefetch_related("audit_events")
    )
    serializer_class = DiscrepancySerializer

