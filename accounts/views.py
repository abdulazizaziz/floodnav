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
from .models import AuditLog, UserSession
from .permissions import AdministrativePermission
from .serializers import (RoleSerializer, PermissionSerializer, UserAdminSerializer,
    SessionSerializer, AuditSerializer, PermissionAssignmentSerializer, RoleAssignmentSerializer,
    LogoutSerializer)
from .services import (audit, revoke_sessions, lock_users, administrator_ids,
    protect_last_administrator, ensure_delegable, reject_self_role_change)


class AuthUserViewSet(DjoserUserViewSet):
    def get_queryset(self):
        # Djoser hides users based on is_staff; use explicit model permission instead.
        qs = get_user_model().objects.all().order_by("pk")
        if self.request.user.is_authenticated and self.request.user.has_perm("auth.view_user"):
            return qs
        return qs.filter(pk=self.request.user.pk)


class RoleViewSet(viewsets.ModelViewSet):
    queryset = Group.objects.all().order_by("pk")
    serializer_class = RoleSerializer
    permission_classes = [AdministrativePermission]
    http_method_names = ["get", "post", "patch", "delete", "put", "head", "options"]
    required_permissions = {
        "list": ("auth.view_group",), "retrieve": ("auth.view_group",),
        "create": ("accounts.manage_roles", "auth.add_group"),
        "partial_update": ("accounts.manage_roles", "auth.change_group"),
        "update": ("accounts.manage_roles", "auth.change_group"),
        "destroy": ("accounts.manage_roles", "auth.delete_group"),
        "permissions": ("accounts.manage_permissions", "auth.view_permission", "auth.change_group"),
    }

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
            return Response(PermissionSerializer(role.permissions.select_related("content_type").order_by("pk"), many=True).data)
        serializer = PermissionAssignmentSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            lock_users()
            role = Group.objects.select_for_update().get(pk=role.pk)
            reject_self_role_change(request.user, role.user_set.all())
            permissions = serializer.validated_data["permissions"]
            # Both additions and removals require authority over the affected permissions.
            ensure_delegable(request.user, list(role.permissions.select_related("content_type")) + permissions)
            if role.name == "Administrator":
                mandatory = {"accounts.manage_roles", "accounts.manage_permissions", "auth.change_user",
                             "auth.view_user", "auth.view_group", "auth.view_permission", "auth.change_group"}
                if not mandatory.issubset({f"{perm.content_type.app_label}.{perm.codename}" for perm in permissions}):
                    raise ValidationError("Administrator recovery permissions must be retained.")
            role.permissions.set(permissions)
            audit(request.user, "role.permissions", role, {"permission_ids": [x.pk for x in permissions]})
        return Response(PermissionSerializer(permissions, many=True).data)


class PermissionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Permission.objects.select_related("content_type").order_by("content_type__app_label", "codename")
    serializer_class = PermissionSerializer
    permission_classes = [AdministrativePermission]
    required_permissions = {"list": ("auth.view_permission",), "retrieve": ("auth.view_permission",)}


class UserViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = get_user_model().objects.all().order_by("pk")
    serializer_class = UserAdminSerializer
    permission_classes = [AdministrativePermission]
    http_method_names = ["get", "patch", "post", "put", "head", "options"]
    required_permissions = {
        "list": ("auth.view_user",), "retrieve": ("auth.view_user",),
        "partial_update": ("auth.change_user",),
        "roles": ("accounts.manage_roles", "auth.change_user", "auth.view_group"),
        "activate": ("accounts.activate_user",), "deactivate": ("accounts.deactivate_user",),
    }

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
    required_permissions = {"list": ("accounts.view_auditlog",)}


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
        return Response({"permissions": sorted(request.user.get_all_permissions()),
                         "roles": list(request.user.groups.order_by("name").values_list("name", flat=True))})
