import uuid
from datetime import datetime, timezone as dt_timezone
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from django.utils import timezone
from djoser.serializers import UserCreateSerializer, UserSerializer
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer, TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
from .models import UserSession, AuditLog


class SafeRegistrationSerializer(UserCreateSerializer):
    def validate(self, attrs):
        forbidden = {"is_staff", "is_superuser", "is_active", "groups", "roles", "user_permissions"}
        if forbidden.intersection(self.initial_data):
            raise serializers.ValidationError("Privileged fields are not accepted.")
        return super().validate(attrs)


class SafeUserSerializer(UserSerializer):
    class Meta(UserSerializer.Meta):
        fields = ("id", "username", "email", "first_name", "last_name")
        read_only_fields = ("id",)

    def to_internal_value(self, data):
        if set(data) - set(self.fields):
            raise serializers.ValidationError({"non_field_errors": ["Unknown or privileged fields are not accepted."]})
        return super().to_internal_value(data)


class LoginSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["sid"] = str(uuid.uuid4())
        return token

    @transaction.atomic
    def validate(self, attrs):
        # Lock before token issuance (OutstandingToken holds a user foreign key).
        get_user_model().objects.select_for_update().filter(
            **{get_user_model().USERNAME_FIELD: attrs.get(get_user_model().USERNAME_FIELD)}).first()
        data = super().validate(attrs)
        user = get_user_model().objects.select_for_update().get(pk=self.user.pk)
        if not user.is_active:
            raise AuthenticationFailed("Account is inactive.")
        token = RefreshToken(data["refresh"])
        request = self.context.get("request")
        device = request.data.get("device_name", "Unknown device") if request else "Unknown device"
        if not isinstance(device, str) or len(device) > 255:
            raise serializers.ValidationError({"device_name": "Must be a string of at most 255 characters."})
        UserSession.objects.create(id=token["sid"], user=user, device_name=device,
            refresh_jti=token["jti"], expires_at=datetime.fromtimestamp(token["exp"], dt_timezone.utc))
        OutstandingToken.objects.filter(jti=token["jti"]).update(token="")
        return data


class RefreshSerializer(TokenRefreshSerializer):
    @transaction.atomic
    def validate(self, attrs):
        token = RefreshToken(attrs["refresh"])
        user = get_user_model().objects.select_for_update().filter(pk=token.get("user_id"), is_active=True).first()
        if user is None:
            raise AuthenticationFailed("Account is inactive or unavailable.")
        session = UserSession.objects.select_for_update().filter(user=user, refresh_jti=token["jti"],
                    revoked=False, expires_at__gt=timezone.now()).first()
        if session is None or str(session.pk) != token.get("sid"):
            raise AuthenticationFailed("Session expired or revoked.")
        data = super().validate(attrs)
        rotated = RefreshToken(data["refresh"])
        session.refresh_jti = rotated["jti"]
        session.expires_at = datetime.fromtimestamp(rotated["exp"], dt_timezone.utc)
        session.last_activity = timezone.now()
        session.save(update_fields=["refresh_jti", "expires_at", "last_activity"])
        OutstandingToken.objects.filter(jti=rotated["jti"]).update(token="")
        return data


class RoleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Group
        fields = ("id", "name")


class PermissionSerializer(serializers.ModelSerializer):
    app_label = serializers.CharField(source="content_type.app_label", read_only=True)
    model = serializers.CharField(source="content_type.model", read_only=True)
    class Meta:
        model = Permission
        fields = ("id", "name", "codename", "app_label", "model")


class UserAdminSerializer(SafeUserSerializer):
    class Meta(SafeUserSerializer.Meta):
        fields = (*SafeUserSerializer.Meta.fields, "is_active")
        read_only_fields = ("id", "is_active")

    def to_internal_value(self, data):
        if "is_active" in data:
            raise serializers.ValidationError({"is_active": ["Use the activation/deactivation action."]})
        return super().to_internal_value(data)


class SessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = UserSession
        fields = ("id", "device_name", "created_at", "last_activity", "expires_at", "revoked")
        read_only_fields = fields


class AuditSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ("id", "actor", "action", "target_model", "target_id", "timestamp", "metadata")
        read_only_fields = fields


class PermissionAssignmentSerializer(serializers.Serializer):
    permissions = serializers.PrimaryKeyRelatedField(many=True, queryset=Permission.objects.select_related("content_type"))


class RoleAssignmentSerializer(serializers.Serializer):
    roles = serializers.PrimaryKeyRelatedField(many=True, queryset=Group.objects.all())


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField(write_only=True)
