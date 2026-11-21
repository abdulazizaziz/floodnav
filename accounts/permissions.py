from rest_framework.permissions import BasePermission, DjangoModelPermissions


class ModelPermissions(DjangoModelPermissions):
    perms_map = {**DjangoModelPermissions.perms_map, "GET": ["%(app_label)s.view_%(model_name)s"],
                 "HEAD": ["%(app_label)s.view_%(model_name)s"], "OPTIONS": ["%(app_label)s.view_%(model_name)s"]}


class AdministrativePermission(BasePermission):
    def has_permission(self, request, view):
        required = view.required_permissions.get(view.action, ())
        return bool(request.user.is_authenticated and required and request.user.has_perms(required))


class DjoserUserPermission(BasePermission):
    def has_permission(self, request, view):
        if not request.user.is_authenticated:
            return False
        if view.action == "me":
            return request.method in ("GET", "PUT", "PATCH", "HEAD", "OPTIONS")
        if view.action == "list":
            return request.user.has_perm("auth.view_user")
        if view.action == "retrieve":
            return True
        # Mutations of other accounts must use the audited administrative API.
        return False

    def has_object_permission(self, request, view, obj):
        return obj.pk == request.user.pk or (request.method in ("GET", "HEAD", "OPTIONS") and request.user.has_perm("auth.view_user"))
