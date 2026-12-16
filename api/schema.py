"""OpenAPI adapters for existing auth APIs; runtime authentication stays unchanged."""
from drf_spectacular.contrib.rest_framework_simplejwt import SimpleJWTScheme
from drf_spectacular.extensions import OpenApiViewExtension
from drf_spectacular.utils import extend_schema, OpenApiTypes

class SessionJWTScheme(SimpleJWTScheme):
    target_class = 'accounts.authentication.SessionJWTAuthentication'
    name = 'bearerAuth'
    priority = 1

class LogoutSchema(OpenApiViewExtension):
    target_class = 'accounts.views.LogoutView'

    def view_replacement(self):
        from rest_framework import serializers
        from accounts.serializers import LogoutSerializer
        class DocumentedLogout(self.target_class):
            @extend_schema(request=LogoutSerializer,responses={204:None})
            def post(self,request):
                return super().post(request)
        return DocumentedLogout

class LogoutAllSchema(OpenApiViewExtension):
    target_class = 'accounts.views.LogoutAllView'

    def view_replacement(self):
        class DocumentedLogoutAll(self.target_class):
            @extend_schema(request=None,responses={204:None})
            def post(self,request):
                return super().post(request)
        return DocumentedLogoutAll

class EffectivePermissionsSchema(OpenApiViewExtension):
    target_class = 'accounts.views.EffectivePermissionsView'

    def view_replacement(self):
        from accounts.serializers import AccessMetadataSerializer
        class DocumentedPermissions(self.target_class):
            @extend_schema(responses=AccessMetadataSerializer)
            def get(self,request):
                return super().get(request)
        return DocumentedPermissions


class LoginSchema(OpenApiViewExtension):
    target_class = 'rest_framework_simplejwt.views.TokenObtainPairView'

    def view_replacement(self):
        from accounts.serializers import TokenResponseSerializer
        class DocumentedLogin(self.target_class):
            @extend_schema(responses=TokenResponseSerializer)
            def post(self, request, *args, **kwargs):
                return super().post(request, *args, **kwargs)
        return DocumentedLogin


class RefreshSchema(LoginSchema):
    target_class = 'rest_framework_simplejwt.views.TokenRefreshView'

class SessionsSchema(OpenApiViewExtension):
    target_class = 'accounts.views.SessionViewSet'

    def view_replacement(self):
        from accounts.models import UserSession
        class DocumentedSessions(self.target_class):
            queryset = UserSession.objects.none()

            def get_queryset(self):
                if getattr(self,'swagger_fake_view',False):
                    return UserSession.objects.none()
                return super().get_queryset()
        return DocumentedSessions
