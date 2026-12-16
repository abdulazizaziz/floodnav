"""Read-only, allowlisted map data. Administrative restrictions stay private."""
import hashlib
import json
from django.db.models import Prefetch, Q
from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from drf_spectacular.utils import extend_schema, OpenApiTypes
from geography.models import active_regions
from geography.serializers import SpatialQuerySerializer
from geography.spatial import ATTRIBUTION, bounding_query
from .models import RoadEdge
from .services import effective_restrictions, active_hazards, road_condition


def condition_state():
    from navigation.graph import current_version
    now = timezone.now()
    restrictions = list(effective_restrictions(now).values_list('pk', 'expires_at'))
    hazards = list(active_hazards(now).values_list('pk', 'expires_at'))
    version = current_version()
    token = hashlib.sha256(json.dumps([version, sorted(pk for pk, _ in restrictions),
        sorted(pk for pk, _ in hazards)]).encode()).hexdigest()[:24]
    expirations = [expiry for _, expiry in restrictions + hazards if expiry]
    return {'graph_version': version, 'condition_revision': token,
            'next_change_at': min(expirations) if expirations else None, 'checked_at': now}


class MapQuerySerializer(SpatialQuerySerializer):
    region_id = serializers.IntegerField(min_value=1, required=False)
    reported_only = serializers.BooleanField(default=False)


class PublicRoadViewSet(viewsets.GenericViewSet):
    permission_classes = [AllowAny]
    serializer_class = MapQuerySerializer
    http_method_names = ['get', 'head', 'options']

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=['get'])
    def revision(self, request):
        return Response(condition_state())

    @extend_schema(parameters=[MapQuerySerializer], responses=OpenApiTypes.OBJECT)
    def list(self, request):
        params = MapQuerySerializer(data=request.query_params.dict())
        params.is_valid(raise_exception=True)
        data = params.validated_data
        if 'bbox' not in data and 'region_id' not in data:
            raise ValidationError('Provide bbox or region_id to limit the map query.')
        before = condition_state()
        edges = RoadEdge.objects.filter(region__in=active_regions(), in_network=True).prefetch_related(
            Prefetch('restrictions', queryset=effective_restrictions(), to_attr='active_restrictions'))
        if 'region_id' in data:
            edges = edges.filter(region_id=data['region_id'])
        if 'bbox' in data:
            edges = bounding_query(edges, data['bbox'])
        imported_count = edges.count()
        if data.get('reported_only'):
            edges = edges.filter(Q(risk_level__isnull=False) | Q(is_accessible=False) |
                Q(pk__in=effective_restrictions().values('edge_id')))
        page = self.paginate_queryset(edges)
        features = [{'type': 'Feature', 'id': edge.pk, 'geometry': edge.geometry, 'properties': {
            'name': edge.name, 'road_type': edge.road_type, 'one_way': edge.one_way,
            **road_condition(edge, edge.active_restrictions)}} for edge in page]
        after = condition_state()
        if before['condition_revision'] != after['condition_revision']:
            from navigation.graph import NetworkChanged
            raise NetworkChanged()
        response = self.get_paginated_response(features)
        response.data.update(type='FeatureCollection', features=response.data.pop('results'),
                             attribution=ATTRIBUTION, imported_count=imported_count,
                             omitted_unassessed_count=imported_count-response.data['count'], **after)
        return response

    @extend_schema(parameters=[MapQuerySerializer], responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=['get'])
    def hazards(self, request):
        from shapely.geometry import box, shape, mapping
        from shapely.ops import unary_union
        params = MapQuerySerializer(data=request.query_params.dict())
        params.is_valid(raise_exception=True)
        data = params.validated_data
        if 'bbox' not in data and 'region_id' not in data:
            raise ValidationError('Provide bbox or region_id to limit the map query.')
        before = condition_state()
        regions = active_regions()
        if 'region_id' in data:
            regions = regions.filter(pk=data['region_id'])
        if 'bbox' in data:
            regions = bounding_query(regions, data['bbox'])
        polygons = [shape(boundary) for boundary in regions.values_list('boundary', flat=True)]
        viewport = box(*data['bbox']) if 'bbox' in data else None
        # Only hazards intersecting published regions may be read publicly.
        ids = [hazard.pk for hazard in active_hazards() if
               (viewport is None or viewport.intersects(shape(hazard.boundary))) and
               any(p.intersects(shape(hazard.boundary)) for p in polygons)]
        page = self.paginate_queryset(active_hazards().filter(pk__in=ids))
        published = unary_union(polygons)
        features = [{'type': 'Feature', 'id': area.pk, 'geometry': mapping(shape(area.boundary).intersection(published)),
            'properties': {'risk_level': area.risk_level, 'blocks_access': area.blocks_access,
                           'expires_at': area.expires_at}} for area in page]
        after = condition_state()
        if before['condition_revision'] != after['condition_revision']:
            from navigation.graph import NetworkChanged
            raise NetworkChanged()
        response = self.get_paginated_response(features)
        response.data.update(type='FeatureCollection', features=response.data.pop('results'), attribution=ATTRIBUTION, **after)
        return response
