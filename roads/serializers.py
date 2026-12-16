import math
from django.utils import timezone
from rest_framework import serializers
from geography.fields import FiniteFloatField
from .models import RoadNode, RoadEdge, RoadRestriction

class RoadNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoadNode
        fields = '__all__'

class RoadEdgeSerializer(serializers.ModelSerializer):
    effective_accessible = serializers.SerializerMethodField()
    effective_risk_level = serializers.SerializerMethodField()

    def active_restrictions(self,obj):
        if hasattr(obj,'active_restrictions'):
            return obj.active_restrictions
        from .services import effective_restrictions
        obj.active_restrictions = list(effective_restrictions().filter(edge=obj))
        return obj.active_restrictions

    def get_effective_risk_level(self,obj) -> float:
        return max([obj.risk_level]+[r.risk_level for r in self.active_restrictions(obj)])

    def get_effective_accessible(self,obj) -> bool:
        from django.conf import settings
        region = obj.region
        enabled = region.is_active and region.district.is_active and region.district.province.is_active and region.district.province.country.is_active
        return (obj.is_accessible and obj.in_network and enabled
            and self.get_effective_risk_level(obj) < settings.ROUTING_HAZARD_THRESHOLD
            and not any(r.blocks_access for r in self.active_restrictions(obj)))

    class Meta:
        model = RoadEdge
        fields = '__all__'
        read_only_fields = [f.name for f in RoadEdge._meta.fields if f.name != 'risk_level']

    def to_internal_value(self,data):
        if 'is_accessible' in data:
            raise serializers.ValidationError({'is_accessible':'Use block/unblock with the dedicated close/reopen module permission.'})
        return super().to_internal_value(data)

    def validate_risk_level(self, value):
        if not math.isfinite(value):
            raise serializers.ValidationError('Risk must be finite.')
        return value

class RoadRestrictionSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoadRestriction
        fields = '__all__'

class BlockRoadSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500)
    expires_at = serializers.DateTimeField(required=False, allow_null=True)
    both_directions = serializers.BooleanField(default=True)

    def validate_expires_at(self, value):
        if value and value <= timezone.now():
            raise serializers.ValidationError('Expiration must be in the future.')
        return value

class UnblockRoadSerializer(serializers.Serializer):
    both_directions = serializers.BooleanField(default=True)

class RoadImportSerializer(serializers.Serializer):
    region_id = serializers.IntegerField(min_value=1)

class NearbyRoadSerializer(serializers.Serializer):
    latitude = FiniteFloatField(min_value=-90, max_value=90)
    longitude = FiniteFloatField(min_value=-180, max_value=180)
    radius_m = FiniteFloatField(min_value=1, max_value=10000, default=1000)
    region_id = serializers.IntegerField(min_value=1, required=False)
    limit = serializers.IntegerField(min_value=1, max_value=100, default=50)

    def validate(self, attrs):
        if not all(math.isfinite(attrs[k]) for k in ('latitude', 'longitude', 'radius_m')):
            raise serializers.ValidationError('Coordinates and radius must be finite.')
        return attrs

class RoadFilterSerializer(serializers.Serializer):
    region_id = serializers.IntegerField(min_value=1, required=False)
    road_type = serializers.CharField(required=False)
    is_accessible = serializers.BooleanField(required=False)
    in_network = serializers.BooleanField(required=False)
    one_way = serializers.BooleanField(required=False)
