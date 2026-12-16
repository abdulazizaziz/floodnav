from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from djoser.views import UserViewSet as DjoserUserViewSet
from rest_framework import mixins, viewsets, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.exceptions import TokenError, InvalidToken
from drf_spectacular.utils import extend_schema
from .models import AuditLog, UserSession
from .module_permissions import module_permissions, has_module_permission, identifiers
from .permissions import AdministrativePermission, SuperuserAccountPermission
from .account_types import access_metadata
from .serializers import (RoleSerializer, PermissionSerializer, UserAdminSerializer,
    SessionSerializer, AuditSerializer, PermissionAssignmentSerializer, RoleAssignmentSerializer,
    LogoutSerializer, AccountTypeSerializer, AccessMetadataSerializer)
from .services import (audit, revoke_sessions, lock_users, administrator_ids,
    protect_last_administrator, ensure_delegable, reject_self_role_change, replace_module_permissions, change_account_type)


class AuthUserViewSet(DjoserUserViewSet):
    def get_queryset(self):
        # Djoser hides users based on is_staff; use the Accounts module permission instead.
        qs = get_user_model().objects.all().order_by("pk")
        if self.request.user.is_authenticated and has_module_permission(self.request.user, "accounts.view"):
            return qs
        return qs.filter(pk=self.request.user.pk)


class RoleViewSet(viewsets.ModelViewSet):
    queryset = Group.objects.all().order_by("pk")
    serializer_class = RoleSerializer
    permission_classes = [AdministrativePermission]
    http_method_names = ["get", "post", "patch", "delete", "put", "head", "options"]
    permission_module = "roles"
    permission_action_map = {"permissions": {"GET": "view", "PUT": "manage_permissions"}}


    def perform_create(self, serializer):
        with transaction.atomic():
            role = serializer.save()
            audit(self.request.user, "role.create", role)

    def perform_update(self, serializer):
        with transaction.atomic():
            lock_users()
            role = Group.objects.select_for_update().get(pk=serializer.instance.pk)
            reject_self_role_change(self.request.user, role.user_set.all())
            if role.name == "Administrator" and serializer.validated_data.get("name", role.name) != role.name:
                raise ValidationError("The Administrator group cannot be renamed.")
            serializer.instance = role
            role = serializer.save()
            audit(self.request.user, "role.update", role)

    def perform_destroy(self, instance):
        with transaction.atomic():
            lock_users()
            instance = Group.objects.select_for_update().get(pk=instance.pk)
            reject_self_role_change(self.request.user, instance.user_set.all())
            if instance.name == "Administrator":
                raise ValidationError("The Administrator group cannot be deleted.")
            audit(self.request.user, "role.delete", instance)
            instance.delete()

    @action(detail=True, methods=["get", "put"])
    def permissions(self, request, pk=None):
        role = self.get_object()
        if request.method == "GET":
            return Response(PermissionSerializer(module_permissions().filter(group=role).order_by("pk"), many=True).data)
        serializer = PermissionAssignmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        permissions = serializer.validated_data["permissions"]
        replace_module_permissions(request.user, role, permissions)
        return Response(PermissionSerializer(permissions, many=True).data)


class PermissionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Permission.objects.none()
    serializer_class = PermissionSerializer
    permission_classes = [AdministrativePermission]
    permission_module = "roles"

    def get_queryset(self):
        return module_permissions().order_by("content_type__app_label", "codename")


class UserViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = get_user_model().objects.all().order_by("pk")
    serializer_class = UserAdminSerializer
    permission_classes = [AdministrativePermission]
    http_method_names = ["get", "patch", "post", "put", "head", "options"]
    permission_module = "accounts"
    permission_action_map = {
        "roles": {"GET": "view", "PUT": "assign_roles"},
        "activate": "activate", "deactivate": "deactivate",
    }

    @extend_schema(responses=AccessMetadataSerializer)
    @action(detail=True, methods=["put"], url_path="account-type",
            permission_classes=[SuperuserAccountPermission], serializer_class=AccountTypeSerializer)
    def account_type(self, request, pk=None):
        serializer = AccountTypeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = change_account_type(request.user, self.get_object(), serializer.validated_data["account_type"])
        return Response(access_metadata(user))


    def perform_update(self, serializer):
        with transaction.atomic():
            lock_users()
            target = get_user_model().objects.get(pk=serializer.instance.pk)
            # Editing a more privileged account's recovery email is also escalation.
            if target.pk != self.request.user.pk:
                if target.is_superuser and not self.request.user.is_superuser:
                    raise PermissionDenied("Cannot modify a superuser.")
                if target.is_staff and not self.request.user.is_staff:
                    raise PermissionDenied("Cannot modify a staff account.")
                ensure_delegable(self.request.user, Permission.objects.select_related("content_type").filter(
                    Q(group__user=target) | Q(user=target)).distinct())
            user = serializer.save()
            audit(self.request.user, "user.update", user, {"fields": list(serializer.validated_data)})

    @action(detail=True, methods=["get", "put"])
    def roles(self, request, pk=None):
        user = self.get_object()
        if request.method == "GET":
            return Response(RoleSerializer(user.groups.all().order_by("pk"), many=True).data)
        serializer = RoleAssignmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            lock_users()
            user = get_user_model().objects.get(pk=user.pk)
            reject_self_role_change(request.user, [user])
            if user.is_superuser and not request.user.is_superuser:
                raise PermissionDenied("Cannot modify a superuser.")
            before = administrator_ids()
            roles = serializer.validated_data["roles"]
            affected = list(user.groups.all()) + roles
            ensure_delegable(request.user, Permission.objects.select_related("content_type").filter(group__in=affected).distinct())
            user.groups.set(roles)
            protect_last_administrator(before)
            audit(request.user, "user.roles", user, {"role_ids": [x.pk for x in roles]})
        return Response(RoleSerializer(roles, many=True).data)

    def set_active(self, request, active):
        target = self.get_object()
        with transaction.atomic():
            lock_users()
            user = get_user_model().objects.get(pk=target.pk)
            if user.pk == request.user.pk:
                raise PermissionDenied("Cannot change your own activation status.")
            if user.is_superuser and not request.user.is_superuser:
                raise PermissionDenied("Cannot modify a superuser.")
            before = administrator_ids()
            user.is_active = active
            user.save(update_fields=["is_active"])
            protect_last_administrator(before)
            audit(request.user, "user.activate" if active else "user.deactivate", user)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"])
    def activate(self, request, pk=None):
        return self.set_active(request, True)

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        return self.set_active(request, False)


class AuditViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = AuditLog.objects.select_related("actor").all()
    serializer_class = AuditSerializer
    permission_classes = [AdministrativePermission]
    permission_module = "audit_logs"


class SessionViewSet(mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    serializer_class = SessionSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return UserSession.objects.filter(user=self.request.user).order_by("-created_at")

    def perform_destroy(self, instance):
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=self.request.user.pk)
            instance.refresh_from_db()
            revoke_sessions(self.request.user, instance)
            audit(self.request.user, "session.revoke", instance)


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            token = RefreshToken(serializer.validated_data["refresh"])
        except TokenError as exc:
            raise InvalidToken() from exc
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            session = get_object_or_404(UserSession, user=request.user, refresh_jti=token["jti"])
            revoke_sessions(request.user, session)
            audit(request.user, "session.logout", session)
        return Response(status=status.HTTP_204_NO_CONTENT)


class LogoutAllView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            revoke_sessions(request.user)
            audit(request.user, "session.logout_all", request.user)
        return Response(status=status.HTTP_204_NO_CONTENT)


class EffectivePermissionsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(access_metadata(request.user))
