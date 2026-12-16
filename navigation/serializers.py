import math
from django.conf import settings
from rest_framework import serializers
from geography.fields import FiniteFloatField

class CoordinateSerializer(serializers.Serializer):
    latitude = FiniteFloatField(min_value=-90,max_value=90)
    longitude = FiniteFloatField(min_value=-180,max_value=180)

    def validate(self, attrs):
        if any(not math.isfinite(value) for value in attrs.values()):
            raise serializers.ValidationError('Coordinates must be finite.')
        return attrs

class RouteRequestSerializer(serializers.Serializer):
    region_id = serializers.IntegerField(min_value=1,required=False,
        help_text='Optional. Otherwise choose the smallest active imported region containing both coordinates.')
    source = CoordinateSerializer()
    destination = CoordinateSerializer()
    algorithm = serializers.ChoiceField(choices=['dijkstra','astar'],default='astar')
    mode = serializers.ChoiceField(choices=['shortest','safest'],default='shortest')
    max_risk = serializers.FloatField(min_value=0.001,max_value=1,required=False,
        help_text='Exclude edges at or above this risk. Cannot relax the server hazard threshold.')
    alternatives = serializers.IntegerField(min_value=1,max_value=5,default=3)

    def validate_max_risk(self, value):
        if not math.isfinite(value) or value > settings.ROUTING_HAZARD_THRESHOLD:
            raise serializers.ValidationError('Risk must be finite and no greater than the configured hazard threshold.')
        return value

class BatchRequestSerializer(serializers.Serializer):
    requests = RouteRequestSerializer(many=True)

    def validate_requests(self, value):
        if not 1 <= len(value) <= settings.ROUTING_BATCH_MAX:
            raise serializers.ValidationError(f'Provide between 1 and {settings.ROUTING_BATCH_MAX} route requests.')
        return value

class RouteResponseSerializer(serializers.Serializer):
    algorithm = serializers.CharField()
    mode = serializers.CharField()
    graph_version = serializers.IntegerField()
    snapped_source = serializers.DictField()
    snapped_destination = serializers.DictField()
    routes = serializers.ListField(child=serializers.DictField())
    execution_ms = serializers.FloatField()
    attribution = serializers.DictField()
