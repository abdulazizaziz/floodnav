from rest_framework.permissions import BasePermission
from .module_permissions import has_module_permission, identifiers

METHOD_ACTIONS = {"GET": "view", "HEAD": "view", "OPTIONS": "view", "POST": "create",
                  "PUT": "update", "PATCH": "update", "DELETE": "delete"}
STANDARD_VIEWSET_ACTIONS = {"list", "retrieve", "create", "update", "partial_update", "destroy", "metadata"}


def required_module_permission(request, view):
    module = getattr(view, "permission_module", None)
    action = getattr(view, "action", None)
    overrides = getattr(view, "permission_action_map", {})
    if action in overrides:
        operation = overrides[action]
        if isinstance(operation, dict):
            operation = operation.get(request.method)
    elif action and action not in STANDARD_VIEWSET_ACTIONS:
        # Explicit custom names (verify, assign, resolve) require their own grant.
        operation = action
    else:
        operation = METHOD_ACTIONS.get(request.method)
    identifier = f"{module}.{operation}"
    return identifier if identifier in identifiers() else None


class ModulePermission(BasePermission):
    """Combine with a separate object policy and a scoped queryset."""
    def has_permission(self, request, view):
        return has_module_permission(request.user, required_module_permission(request, view))


# Backwards-compatible imports now enforce module grants, never model grants.
class ModelPermissions(ModulePermission):
    pass


class AdministrativePermission(ModulePermission):
    pass


class SuperuserAccountPermission(BasePermission):
    def has_permission(self, request, view):
        from .account_types import is_admin_account
        return is_admin_account(request.user) and request.user.is_superuser


class StaffAdministrativeAccountPermission(BasePermission):
    def has_permission(self, request, view):
        from .account_types import is_admin_account
        return is_admin_account(request.user) and request.user.is_staff


class DjoserUserPermission(BasePermission):
    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        if view.action == "me":
            return request.method in ("GET", "PUT", "PATCH", "HEAD", "OPTIONS")
        if view.action == "list":
            return has_module_permission(request.user, "accounts.view")
        return view.action == "retrieve"

    def has_object_permission(self, request, view, obj):
        return obj.pk == request.user.pk or (request.method in ("GET", "HEAD", "OPTIONS") and
                                             has_module_permission(request.user, "accounts.view"))
