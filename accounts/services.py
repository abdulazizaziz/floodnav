from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db.models import Q
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken, BlacklistedToken
from .models import AuditLog, UserSession


def audit(actor, action, target, metadata=None):
    AuditLog.objects.create(actor=actor, action=action, target_model=target._meta.label_lower,
                            target_id=str(target.pk), metadata=metadata or {})


def revoke_sessions(user, session=None):
    sessions = UserSession.objects.filter(user=user, revoked=False)
    tokens = OutstandingToken.objects.filter(user=user)
    if session is not None:
        sessions = sessions.filter(pk=session.pk)
        tokens = tokens.filter(jti=session.refresh_jti)
    for token in tokens:
        BlacklistedToken.objects.get_or_create(token=token)
    sessions.update(revoked=True, last_activity=timezone.now())


def lock_users():
    # Serialize administrative changes on existing user rows, in a stable order.
    return list(get_user_model().objects.select_for_update().order_by("pk"))


def administrator_ids():
    User = get_user_model()
    return set(User.objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(profile__account_type="ADMIN", groups__name="Administrator")
    ).values_list("pk", flat=True))


@transaction.atomic
def change_account_type(actor, target, value):
    from .models import UserProfile
    from .account_types import is_admin_account
    if not is_admin_account(actor) or not actor.is_superuser:
        raise PermissionDenied("Only superusers may change account types.")
    if actor.pk == target.pk:
        raise PermissionDenied("You cannot change your own account type.")
    lock_users()
    target = get_user_model().objects.get(pk=target.pk)
    if target.is_superuser and value != UserProfile.AccountType.ADMIN:
        raise ValidationError("A superuser must remain an administrative account.")
    before = administrator_ids()
    profile = UserProfile.objects.select_for_update().get(user=target)
    previous = profile.account_type
    if previous != value:
        profile.account_type = value
        profile.save(update_fields=["account_type", "updated_at"])
        protect_last_administrator(before)
        revoke_sessions(target)
        audit(actor, "user.account_type", target, {"before": previous, "after": value})
    return target


def protect_last_administrator(before):
    if before and not administrator_ids():
        raise ValidationError("The final active administrator must be retained.")


def ensure_delegable(actor, permissions):
    if not actor.is_superuser:
        own = actor.get_all_permissions()
        if any(f"{perm.content_type.app_label}.{perm.codename}" not in own for perm in permissions):
            raise PermissionDenied("You cannot delegate permissions you do not possess.")


def reject_self_role_change(actor, users):
    if any(user.pk == actor.pk for user in users):
        raise PermissionDenied("You cannot modify your own roles or their permissions.")


def validate_module_permission_change(actor, role, permissions):
    from .module_permissions import RECOVERY_PERMISSIONS, module_permissions, require_module_permission
    require_module_permission(actor, "roles.manage_permissions")
    reject_self_role_change(actor, role.user_set.all())
    incoming = list(permissions)
    allowed = set(module_permissions().values_list("pk", flat=True))
    if any(permission.pk not in allowed for permission in incoming):
        raise ValidationError("Only registered module permissions may be assigned.")
    current = role.permissions.filter(pk__in=allowed).select_related("content_type")
    ensure_delegable(actor, list(current) + incoming)
    if role.name == "Administrator":
        selected = {f"{permission.content_type.app_label}.{permission.codename}" for permission in incoming}
        if not RECOVERY_PERMISSIONS.issubset(selected):
            raise ValidationError("Administrator recovery permissions must be retained.")


@transaction.atomic
def replace_module_permissions(actor, role, permissions):
    from django.contrib.auth.models import Group
    from .module_permissions import module_permissions
    lock_users()
    role = Group.objects.select_for_update().get(pk=role.pk)
    permissions = list(permissions)
    validate_module_permission_change(actor, role, permissions)
    current = role.permissions.filter(pk__in=module_permissions().values("pk"))
    role.permissions.remove(*current)
    role.permissions.add(*permissions)
    audit(actor, "role.permissions", role, {"permission_ids": [p.pk for p in permissions]})
