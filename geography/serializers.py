from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers
from .fields import FiniteFloatField
from .models import Country, Province, District, Region

class BoundarySerializer(serializers.ModelSerializer):
    def to_internal_value(self, data):
        if 'is_active' in data:
            raise serializers.ValidationError({'is_active':'Use the activate/deactivate endpoint with its dedicated module permission.'})
        return super().to_internal_value(data)

    def validate(self, attrs):
        # Model validation covers uniqueness, GeoJSON and coordinates before save.
        instance = self.instance or self.Meta.model()
        for key, value in attrs.items():
            setattr(instance, key, value)
        from .spatial import geometry
        if 'boundary' in attrs:
            try:
                geometry(attrs['boundary'], ('Polygon', 'MultiPolygon'))
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'boundary': exc.messages})
        return attrs

class CountrySerializer(BoundarySerializer):
    class Meta:
        model = Country
        fields = '__all__'

class ProvinceSerializer(BoundarySerializer):
    class Meta:
        model = Province
        fields = '__all__'

class DistrictSerializer(BoundarySerializer):
    class Meta:
        model = District
        fields = '__all__'

class RegionSerializer(BoundarySerializer):
    class Meta:
        model = Region
        fields = '__all__'


class PublicBoundarySerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    boundary = serializers.JSONField(read_only=True)
    osm_id = serializers.CharField(read_only=True)
    min_lon = serializers.FloatField(read_only=True)
    min_lat = serializers.FloatField(read_only=True)
    max_lon = serializers.FloatField(read_only=True)
    max_lat = serializers.FloatField(read_only=True)

class BoundaryImportSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=['country', 'province', 'district', 'region'])
    location = serializers.CharField(max_length=300)
    name = serializers.CharField(max_length=200, required=False)
    parent_id = serializers.IntegerField(min_value=1, required=False)
    code = serializers.CharField(max_length=3, required=False)

    def validate(self, attrs):
        if attrs['kind'] == 'country' and not attrs.get('code'):
            raise serializers.ValidationError({'code': 'Required for country imports.'})
        if attrs['kind'] != 'country' and not attrs.get('parent_id'):
            raise serializers.ValidationError({'parent_id': 'Required for this boundary kind.'})
        return attrs

class SpatialQuerySerializer(serializers.Serializer):
    bbox = serializers.CharField(required=False, help_text='west,south,east,north in WGS84')
    latitude = FiniteFloatField(min_value=-90, max_value=90, required=False)
    longitude = FiniteFloatField(min_value=-180, max_value=180, required=False)
    is_active = serializers.BooleanField(required=False)
    country = serializers.IntegerField(min_value=1, required=False)
    province = serializers.IntegerField(min_value=1, required=False)
    district = serializers.IntegerField(min_value=1, required=False)

    def validate(self, attrs):
        import math
        if ('latitude' in attrs) != ('longitude' in attrs):
            raise serializers.ValidationError('Both latitude and longitude are required.')
        if 'bbox' in attrs:
            try:
                bounds = tuple(float(x) for x in attrs['bbox'].split(','))
                w, s, e, n = bounds
                if not all(math.isfinite(x) for x in bounds) or not (-180 <= w < e <= 180 and -90 <= s < n <= 90):
                    raise ValueError()
                attrs['bbox'] = bounds
            except (ValueError, TypeError):
                raise serializers.ValidationError({'bbox': 'Expected west,south,east,north without antimeridian crossing.'})
        for key in ('latitude', 'longitude'):
            if key in attrs and not math.isfinite(attrs[key]):
                raise serializers.ValidationError({key: 'Must be finite.'})
        return attrs
