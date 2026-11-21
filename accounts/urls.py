from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import (AuthUserViewSet, RoleViewSet, PermissionViewSet, UserViewSet,
    AuditViewSet, SessionViewSet, LogoutView, LogoutAllView, EffectivePermissionsView)

router = DefaultRouter()
router.register("roles", RoleViewSet)
router.register("permissions", PermissionViewSet)
router.register("users", UserViewSet)
router.register("audit-logs", AuditViewSet)
router.register("auth/sessions", SessionViewSet, basename="session")
auth_router = DefaultRouter()
auth_router.register("users", AuthUserViewSet, basename="djoser-user")
urlpatterns = [
    path("auth/logout/", LogoutView.as_view()),
    path("auth/logout-all/", LogoutAllView.as_view()),
    path("auth/me/permissions/", EffectivePermissionsView.as_view()),
    path("auth/", include(auth_router.urls)),
    path("auth/", include("djoser.urls.jwt")),
    path("", include(router.urls)),
]
