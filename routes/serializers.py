from rest_framework import serializers


class RouteRequestSerializer(serializers.Serializer):
    start_location = serializers.CharField(min_length=2, max_length=200)
    finish_location = serializers.CharField(min_length=2, max_length=200)

    def validate(self, attrs: dict[str, str]) -> dict[str, str]:
        if attrs["start_location"].lower() == attrs["finish_location"].lower():
            raise serializers.ValidationError("Start and finish must be different.")
        return attrs
