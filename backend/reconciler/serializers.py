from rest_framework import serializers


class TriggerReconciliationSerializer(serializers.Serializer):
    window_start = serializers.DateTimeField(required=False, allow_null=True)
    window_end = serializers.DateTimeField(required=False, allow_null=True)
    triggered_by = serializers.CharField(
        max_length=128,
        required=False,
        default="api_operator",
    )

    def validate(self, attrs):
        window_start = attrs.get("window_start")
        window_end = attrs.get("window_end")
        if window_start and window_end and window_start > window_end:
            raise serializers.ValidationError(
                {"window_end": "window_end must be greater than or equal to window_start."}
            )
        return attrs
