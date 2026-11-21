from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db.models import Q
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
        Q(is_superuser=True) | Q(groups__name="Administrator")
    ).values_list("pk", flat=True))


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
