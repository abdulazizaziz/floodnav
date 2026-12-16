"""Module integration contract. Modules supply explicit field mappings and scope.

Use PolicyPermission with PolicyQuerysetMixin. Define policy_permission,
policy_owner_field or policy_assignee_field, policy_area_field and
policy_area_ids(request), and policy_statuses for writable actions. Missing
configuration denies access. Business services must call authorize_record too.
"""
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from .module_permissions import has_module_permission
from .permissions import required_module_permission


def accessible_records(queryset, user, *, permission, owner_field=None,
                       assignee_field=None, area_field=None, area_ids=None, statuses=None,
                       status_field="status", access_filter=None):
    if not has_module_permission(user, permission):
        return queryset.none()
    field = assignee_field or owner_field
    if (not field and access_filter is None) or not area_field or area_ids is None:
        return queryset.none()
    queryset = queryset.filter(**{f"{area_field}__in": area_ids})
    queryset = queryset.filter(**{field: user.pk}) if field else queryset.filter(access_filter)
    if statuses is not None:
        queryset = queryset.filter(**{f"{status_field}__in": statuses})
    return queryset


def authorize_record(queryset, record, user, **policy):
    if not accessible_records(queryset, user, **policy).filter(pk=record.pk).exists():
        raise PermissionDenied("This record is outside your authorized scope or status.")


class PolicyQuerysetMixin:
    def get_policy(self):
        write = self.request.method not in ("GET", "HEAD", "OPTIONS")
        return dict(permission=getattr(self, "policy_permission", None) or required_module_permission(self.request, self),
                    owner_field=getattr(self, "policy_owner_field", None),
                    assignee_field=getattr(self, "policy_assignee_field", None),
                    area_field=getattr(self, "policy_area_field", None),
                    area_ids=self.policy_area_ids(self.request),
                    statuses=getattr(self, "policy_statuses", ()) if write else None,
                    status_field=getattr(self, "policy_status_field", "status"),
                    access_filter=self.policy_access_filter(self.request) if hasattr(self, "policy_access_filter") else None)

    def get_queryset(self):
        return accessible_records(super().get_queryset(), self.request.user, **self.get_policy())


class PolicyPermission(BasePermission):
    def has_permission(self, request, view):
        permission = view.get_policy()["permission"]
        return has_module_permission(request.user, permission)

    def has_object_permission(self, request, view, obj):
        return view.get_queryset().filter(pk=obj.pk).exists()
