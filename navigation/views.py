from drf_spectacular.utils import extend_schema, OpenApiTypes
from rest_framework import viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.decorators import action
from rest_framework.throttling import ScopedRateThrottle
from accounts.permissions import ModulePermission
from .serializers import RouteRequestSerializer, BatchRequestSerializer, RouteResponseSerializer
from .services import calculate_route, calculate_batch

class PublicNavigationViewSet(viewsets.GenericViewSet):
    serializer_class = RouteRequestSerializer
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'navigation'

    @extend_schema(responses=RouteResponseSerializer)
    def create(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(calculate_route(serializer.validated_data))

    @extend_schema(request=RouteRequestSerializer,responses=RouteResponseSerializer)
    @action(detail=False, methods=['post'])
    def alternatives(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(calculate_route(serializer.validated_data,operation='alternatives'))

    @extend_schema(request=BatchRequestSerializer,responses=OpenApiTypes.OBJECT)
    @action(detail=False, methods=['post'],throttle_scope='navigation_batch')
    def batch(self, request):
        serializer = BatchRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(calculate_batch(serializer.validated_data['requests']))

class AdminNavigationViewSet(viewsets.GenericViewSet):
    serializer_class = RouteRequestSerializer
    permission_classes = [ModulePermission]
    permission_module = 'navigation'
    permission_action_map = {'test': 'test_routes', 'compare':'compare'}
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'navigation'

    @extend_schema(responses=RouteResponseSerializer)
    @action(detail=False,methods=['post'])
    def test(self,request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(calculate_route(serializer.validated_data))

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=False,methods=['post'])
    def compare(self,request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(calculate_route(serializer.validated_data,operation='compare'))
