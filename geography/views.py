from django.db.models.deletion import ProtectedError
from drf_spectacular.utils import extend_schema, extend_schema_view, OpenApiTypes
from rest_framework import filters, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from accounts.permissions import ModulePermission
from .models import Country, Province, District, Region
from .serializers import (CountrySerializer, ProvinceSerializer, DistrictSerializer, RegionSerializer,
                          BoundaryImportSerializer, SpatialQuerySerializer)
from .spatial import ATTRIBUTION, bounding_query

@extend_schema_view(list=extend_schema(parameters=[SpatialQuerySerializer]))
class BoundaryViewSet(viewsets.ModelViewSet):
    permission_classes = [ModulePermission]
    permission_module = 'geography'
    permission_action_map = {'activate': 'activate', 'deactivate': 'deactivate', 'geojson': 'view'}
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'osm_id']
    ordering_fields = ['name', 'id']

    def get_queryset(self):
        qs = super().get_queryset()
        params = SpatialQuerySerializer(data=self.request.query_params.dict())
        params.is_valid(raise_exception=True)
        data = params.validated_data
        if getattr(self, 'public', False):
            qs = qs.filter(is_active=True)
            model = qs.model
            if model is Province:
                qs = qs.filter(country__is_active=True)
            elif model is District:
                qs = qs.filter(province__is_active=True, province__country__is_active=True)
            elif model is Region:
                qs = qs.filter(district__is_active=True, district__province__is_active=True,
                               district__province__country__is_active=True)
        elif 'is_active' in data:
            qs = qs.filter(is_active=data['is_active'])
        for field in ('country', 'province', 'district'):
            if field in data and field in {f.name for f in qs.model._meta.fields}:
                qs = qs.filter(**{f'{field}_id': data[field]})
        if 'bbox' in data:
            qs = bounding_query(qs, data['bbox'])
        if 'latitude' in data:
            from shapely.geometry import Point, shape
            lon, lat = data['longitude'], data['latitude']
            candidates = bounding_query(qs, (lon, lat, lon, lat))
            qs = qs.filter(pk__in=[pk for pk, geo in candidates.values_list('pk', 'boundary')
                                   if shape(geo).covers(Point(lon, lat))])
        return qs

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError('Remove dependent boundaries and road networks before deleting this boundary.')

    @extend_schema(request=None)
    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        obj = self.get_object()
        obj.is_active = True
        obj.save(update_fields=['is_active'])
        return Response(self.get_serializer(obj).data)

    @extend_schema(request=None)
    @action(detail=True, methods=['post'])
    def deactivate(self, request, pk=None):
        obj = self.get_object()
        obj.is_active = False
        obj.save(update_fields=['is_active'])
        return Response(self.get_serializer(obj).data)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=['get'])
    def geojson(self, request, pk=None):
        obj = self.get_object()
        return Response({'type': 'Feature', 'id': obj.pk, 'geometry': obj.boundary,
            'properties': {'name': obj.name, 'is_active': obj.is_active}, 'attribution': ATTRIBUTION})

class CountryViewSet(BoundaryViewSet):
    queryset = Country.objects.all()
    serializer_class = CountrySerializer

class ProvinceViewSet(BoundaryViewSet):
    queryset = Province.objects.all()
    serializer_class = ProvinceSerializer

class DistrictViewSet(BoundaryViewSet):
    queryset = District.objects.all()
    serializer_class = DistrictSerializer

class RegionViewSet(BoundaryViewSet):
    queryset = Region.objects.all()
    serializer_class = RegionSerializer

# Explicit read-only action maps keep public endpoints from inheriting writes.
class PublicBoundaryMixin:
    permission_classes = [AllowAny]
    public = True
    http_method_names = ['get', 'head', 'options']

    def get_serializer_class(self):
        from .serializers import PublicBoundarySerializer
        return PublicBoundarySerializer

class PublicCountryViewSet(PublicBoundaryMixin, CountryViewSet):
    pass

class PublicProvinceViewSet(PublicBoundaryMixin, ProvinceViewSet):
    pass

class PublicDistrictViewSet(PublicBoundaryMixin, DistrictViewSet):
    pass

class PublicRegionViewSet(PublicBoundaryMixin, RegionViewSet):
    pass

class BoundaryImportViewSet(viewsets.GenericViewSet):
    permission_classes = [ModulePermission]
    permission_module = 'geography'
    permission_action_map = {'create': 'import_data'}
    serializer_class = BoundaryImportSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'osm_import'

    @extend_schema(responses=RegionSerializer)
    def create(self, request):
        from .services import import_boundary
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        obj = import_boundary(**serializer.validated_data)
        result = {Country: CountrySerializer, Province: ProvinceSerializer,
                  District: DistrictSerializer, Region: RegionSerializer}[type(obj)]
        return Response(result(obj).data, status=201)
