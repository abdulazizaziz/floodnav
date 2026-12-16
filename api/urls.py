"""Central registry for every FloodNav API, including authentication and docs.

Include this module once at /api/ from core.urls. Register new module viewsets
here so the browsable API index also discovers their collection/detail/actions.
"""
from django.urls import include, path, re_path
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView, TokenVerifyView

from accounts.views import (
    AuditViewSet, AuthUserViewSet, EffectivePermissionsView, LogoutAllView,
    LogoutView, PermissionViewSet, RoleViewSet, SessionViewSet, UserViewSet,
)
from geography.views import (
    BoundaryImportViewSet, CountryViewSet, DistrictViewSet, ProvinceViewSet,
    PublicCountryViewSet, PublicDistrictViewSet, PublicProvinceViewSet,
    PublicRegionViewSet, RegionViewSet,
)
from navigation.views import AdminNavigationViewSet, PublicNavigationViewSet
from roads.views import RoadEdgeViewSet, RoadImportViewSet, RoadNodeViewSet, RestrictionViewSet
from roads.public import PublicRoadViewSet
from geography.search import PublicPlaceViewSet
from .views import ApiRootView


class ApiRouter(DefaultRouter):
    def get_api_root_view(self, api_urls=None):
        return ApiRootView.as_view()


router = ApiRouter()

# Authentication and account administration: preserve existing reverse names.
router.register('auth/users', AuthUserViewSet, basename='djoser-user')
router.register('auth/sessions', SessionViewSet, basename='session')
router.register('roles', RoleViewSet, basename='group')
router.register('permissions', PermissionViewSet, basename='permission')
router.register('users', UserViewSet, basename='user')
router.register('audit-logs', AuditViewSet, basename='auditlog')

# Public, read-only geography.
router.register('geography/countries', PublicCountryViewSet, basename='public-countries')
router.register('geography/provinces', PublicProvinceViewSet, basename='public-provinces')
router.register('geography/districts', PublicDistrictViewSet, basename='public-districts')
router.register('geography/regions', PublicRegionViewSet, basename='public-regions')
router.register('geography/places', PublicPlaceViewSet, basename='public-places')
router.register('roads/conditions', PublicRoadViewSet, basename='public-road-conditions')

# Administrative geography and boundary imports.
router.register('admin/geography/countries', CountryViewSet, basename='admin-countries')
router.register('admin/geography/provinces', ProvinceViewSet, basename='admin-provinces')
router.register('admin/geography/districts', DistrictViewSet, basename='admin-districts')
router.register('admin/geography/regions', RegionViewSet, basename='admin-regions')
router.register('admin/geography/imports', BoundaryImportViewSet, basename='boundary-import')

# Roads: inspection, map visualization, restrictions and network imports.
router.register('admin/roads/nodes', RoadNodeViewSet, basename='road-node')
router.register('admin/roads/edges', RoadEdgeViewSet, basename='road-edge')
router.register('admin/roads/restrictions', RestrictionViewSet, basename='road-restriction')
router.register('admin/roads/imports', RoadImportViewSet, basename='road-import')

# Public navigation and protected admin tests/comparisons.
router.register('navigation/routes', PublicNavigationViewSet, basename='navigation-route')
router.register('admin/navigation', AdminNavigationViewSet, basename='admin-navigation')

urlpatterns = [
    # Session-aware serializers remain configured in SIMPLE_JWT.
    re_path(r'^auth/jwt/create/?$', TokenObtainPairView.as_view(), name='jwt-create'),
    re_path(r'^auth/jwt/refresh/?$', TokenRefreshView.as_view(), name='jwt-refresh'),
    re_path(r'^auth/jwt/verify/?$', TokenVerifyView.as_view(), name='jwt-verify'),
    path('auth/logout/', LogoutView.as_view(), name='auth-logout'),
    path('auth/logout-all/', LogoutAllView.as_view(), name='auth-logout-all'),
    path('auth/me/permissions/', EffectivePermissionsView.as_view(), name='auth-effective-permissions'),

    path('schema/', SpectacularAPIView.as_view(), name='schema'),
    path('docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),

    # Preserve the previous module discovery URLs as filtered API indexes.
    path('auth/', ApiRootView.as_view(prefix='auth/'), name='auth-api-root'),
    path('geography/', ApiRootView.as_view(prefix='geography/'), name='geography-api-root'),
    path('admin/geography/', ApiRootView.as_view(prefix='admin/geography/'), name='admin-geography-api-root'),
    path('admin/roads/', ApiRootView.as_view(prefix='admin/roads/'), name='roads-api-root'),
    path('navigation/', ApiRootView.as_view(prefix='navigation/'), name='navigation-api-root'),
    path('admin/', ApiRootView.as_view(prefix='admin/'), name='admin-api-root'),

    path('', include(router.urls)),
]
