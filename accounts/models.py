import uuid
from django.conf import settings
from django.db import models


class UserProfile(models.Model):
    class AccountType(models.TextChoices):
        ADMIN = "ADMIN", "Administrator"
        CITIZEN = "CITIZEN", "Citizen"

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile")
    account_type = models.CharField(max_length=7, choices=AccountType.choices, default=AccountType.CITIZEN)
    profile_picture = models.FileField(upload_to="profiles/", blank=True)
    preferred_language = models.CharField(max_length=16, default="en")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(account_type__in=["ADMIN", "CITIZEN"]),
                                              name="valid_account_type")]


class UserSession(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="auth_sessions")
    device_name = models.CharField(max_length=255, default="Unknown device")
    refresh_jti = models.CharField(max_length=255, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_activity = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    revoked = models.BooleanField(default=False)


class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    target_model = models.CharField(max_length=100)
    target_id = models.CharField(max_length=255)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    metadata = models.JSONField(default=dict)

    class Meta:
        ordering = ["-timestamp", "-pk"]
        default_permissions = ("view",)
        permissions = [
            ("manage_roles", "Manage role memberships and definitions"),
            ("manage_permissions", "Manage role permissions"),
            ("activate_user", "Activate users"),
            ("deactivate_user", "Deactivate users"),
        ]


