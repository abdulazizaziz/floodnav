from drf_spectacular.utils import extend_schema, extend_schema_view, OpenApiTypes
from rest_framework import filters, mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from accounts.permissions import ModulePermission
from geography.serializers import SpatialQuerySerializer
from geography.spatial import ATTRIBUTION, bounding_query
from .models import RoadNode, RoadEdge, RoadRestriction
from .serializers import (RoadNodeSerializer, RoadEdgeSerializer, RoadRestrictionSerializer, BlockRoadSerializer,
                          UnblockRoadSerializer, RoadImportSerializer, NearbyRoadSerializer, RoadFilterSerializer)
from . import services

class RoadNodeViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = RoadNode.objects.all()
    serializer_class = RoadNodeSerializer
    permission_classes = [ModulePermission]
    permission_module = 'roads'

    def get_queryset(self):
        params = RoadFilterSerializer(data=self.request.query_params.dict())
        params.is_valid(raise_exception=True)
        qs = super().get_queryset()
        if 'region_id' in params.validated_data:
            qs = qs.filter(region_id=params.validated_data['region_id'])
        return qs

@extend_schema_view(list=extend_schema(parameters=[SpatialQuerySerializer,RoadFilterSerializer]))
class RoadEdgeViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = RoadEdge.objects.select_related('source', 'target','region__district__province__country').all()
    serializer_class = RoadEdgeSerializer
    permission_classes = [ModulePermission]
    permission_module = 'roads'
    permission_action_map = {'block': 'close', 'unblock': 'reopen', 'geojson': 'view', 'nearby': 'view'}
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'road_type']
    ordering_fields = ['id', 'name', 'length_m', 'risk_level']

    def get_queryset(self):
        from django.db.models import Prefetch
        qs = super().get_queryset().prefetch_related(
            Prefetch('restrictions',queryset=services.effective_restrictions(),to_attr='active_restrictions'))
        params = RoadFilterSerializer(data=self.request.query_params.dict())
        params.is_valid(raise_exception=True)
        qs = qs.filter(**params.validated_data)
        spatial = SpatialQuerySerializer(data=self.request.query_params.dict())
        spatial.is_valid(raise_exception=True)
        if 'bbox' in spatial.validated_data:
            qs = bounding_query(qs, spatial.validated_data['bbox'])
        return qs

    @extend_schema(request=BlockRoadSerializer, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=['post'])
    def block(self, request, pk=None):
        serializer = BlockRoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ids = services.block_road(request.user, self.get_object(), **serializer.validated_data)
        return Response({'blocked_edge_ids': ids})

    @extend_schema(request=UnblockRoadSerializer, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=['post'])
    def unblock(self, request, pk=None):
        serializer = UnblockRoadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ids = services.unblock_road(request.user, self.get_object(), **serializer.validated_data)
        return Response({'reopened_manual_edge_ids': ids})

    @extend_schema(parameters=[SpatialQuerySerializer, RoadFilterSerializer], responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=['get'])
    def geojson(self, request):
        # Pagination is mandatory even for map visualization.
        qs = self.filter_queryset(self.get_queryset())
        edges = self.paginate_queryset(qs)
        restrictions = {}
        for item in services.effective_restrictions().filter(edge_id__in=[e.pk for e in edges]):
            restrictions.setdefault(item.edge_id, []).append(item)
        from geography.models import active_regions
        active_ids = set(active_regions().filter(pk__in=[e.region_id for e in edges]).values_list('pk',flat=True))
        features = []
        from django.conf import settings
        for edge in edges:
            active = restrictions.get(edge.pk, [])
            risk = max([edge.risk_level] + [r.risk_level for r in active])
            accessible = edge.region_id in active_ids and edge.in_network and edge.is_accessible and not any(r.blocks_access for r in active) and risk < settings.ROUTING_HAZARD_THRESHOLD
            features.append({'type': 'Feature', 'id': edge.pk, 'geometry': edge.geometry, 'properties': {
                'name': edge.name, 'source': edge.source_id, 'target': edge.target_id,
                'one_way': edge.one_way, 'is_accessible': accessible, 'risk_level': risk,
                'restriction_reasons': [r.reason for r in active]}})
        result = self.get_paginated_response(features)
        result.data.update(type='FeatureCollection', features=result.data.pop('results'), attribution=ATTRIBUTION)
        return result

    @extend_schema(parameters=[NearbyRoadSerializer], responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=['get'])
    def nearby(self, request):
        serializer = NearbyRoadSerializer(data=request.query_params.dict())
        serializer.is_valid(raise_exception=True)
        found = services.nearby_roads(**serializer.validated_data)
        from django.db.models import Prefetch, prefetch_related_objects
        prefetch_related_objects([edge for _,edge in found], 'region__district__province__country',
            Prefetch('restrictions',queryset=services.effective_restrictions(),to_attr='active_restrictions'))
        return Response({'results': [{**RoadEdgeSerializer(edge).data, 'distance_m': distance}
                                     for distance, edge in found], 'attribution': ATTRIBUTION})

class RestrictionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = RoadRestriction.objects.all()
    serializer_class = RoadRestrictionSerializer
    permission_classes = [ModulePermission]
    permission_module = 'roads'

class RoadImportViewSet(viewsets.GenericViewSet):
    serializer_class = RoadImportSerializer
    permission_classes = [ModulePermission]
    permission_module = 'roads'
    permission_action_map = {'create': 'import_network'}
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'osm_import'

    @extend_schema(responses=OpenApiTypes.OBJECT)
    def create(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(services.import_roads(**serializer.validated_data), status=201)
