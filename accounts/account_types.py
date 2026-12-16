"""Account identity is independent of mutable Group/Permission memberships."""
from .models import UserProfile


def account_type(user):
    # Django superusers must retain their recovery access, including newly created ones.
    if user.is_superuser:
        return UserProfile.AccountType.ADMIN
    try:
        return user.profile.account_type
    except UserProfile.DoesNotExist:
        return UserProfile.AccountType.CITIZEN


def is_admin_account(user):
    return bool(user.is_authenticated and user.is_active and account_type(user) == UserProfile.AccountType.ADMIN)


def access_metadata(user):
    from .module_permissions import identifiers
    return {
        "account_type": account_type(user),
        "roles": list(user.groups.order_by("name").values_list("name", flat=True)),
        "permissions": sorted(user.get_all_permissions() & identifiers()) if is_admin_account(user) else [],
    }
