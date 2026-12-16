"""Module registry backed exclusively by Django Permission/Group grants.

Synthetic content types identify modules, not business models; no table is created.
Registration is code configuration, never a request-controlled operation.
"""
import re
from dataclasses import dataclass
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Q

CONTENT_TYPE_MODEL = "module_permission"
STANDARD_ACTIONS = {"view": "View", "create": "Create", "update": "Update", "delete": "Delete"}
RECOVERY_PERMISSIONS = frozenset({"accounts.view", "accounts.assign_roles", "roles.view",
                                "roles.update", "roles.manage_permissions"})


@dataclass(frozen=True)
class Module:
    key: str
    label: str
    actions: tuple


_registry = {}


def register_module(key, label, *, actions=None):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,99}", key) or not isinstance(label, str) or not label.strip():
        raise ImproperlyConfigured("Module keys must be lowercase identifiers and labels nonempty.")
    custom = dict(actions or {})
    if any(not re.fullmatch(r"[a-z][a-z0-9_]{0,99}", action) or not isinstance(title, str) or not title
           for action, title in custom.items()):
        raise ImproperlyConfigured("Module actions must be lowercase identifiers with labels.")
    if set(custom) & set(STANDARD_ACTIONS):
        raise ImproperlyConfigured("Standard module actions cannot be redefined.")
    module = Module(key, label, tuple({**STANDARD_ACTIONS, **custom}.items()))
    existing = _registry.get(key)
    if existing is not None and existing != module:
        raise ImproperlyConfigured(f"Conflicting registration for module {key}.")
    _registry[key] = module
    return module


for _key, _label, _actions in (
    ("accounts", "Accounts", {"assign_roles": "Assign roles", "activate": "Activate users", "deactivate": "Deactivate users"}),
    ("roles", "Roles and permissions", {"manage_permissions": "Manage permissions"}),
    ("audit_logs", "Audit logs", {}),
    ("hazards", "Hazards", {"verify": "Verify", "reject": "Reject"}),
    ("roads", "Roads", {"close": "Close", "reopen": "Reopen", "import_network": "Import network"}),
    ("sos", "SOS", {"assign": "Assign", "resolve": "Resolve"}),
):
    register_module(_key, _label, actions=_actions)


def load_configured_modules():
    for key, config in getattr(settings, "FLOODNAV_PERMISSION_MODULES", {}).items():
        register_module(key, config["label"], actions=config.get("actions"))


def modules():
    return tuple(sorted(_registry.values(), key=lambda module: module.key))


def identifiers():
    return frozenset(f"{module.key}.{action}" for module in modules() for action, _ in module.actions)


def module_permissions(using="default"):
    from django.contrib.auth.models import Permission
    condition = Q(pk__in=[])
    for module in modules():
        condition |= Q(content_type__app_label=module.key, content_type__model=CONTENT_TYPE_MODEL,
                       codename__in=[action for action, _ in module.actions])
    return Permission.objects.using(using).filter(condition).select_related("content_type")


def has_module_permission(user, identifier):
    from .account_types import is_admin_account
    return bool(is_admin_account(user) and identifier in identifiers() and user.has_perm(identifier))


def require_module_permission(user, identifier):
    from rest_framework.exceptions import PermissionDenied
    if not has_module_permission(user, identifier):
        raise PermissionDenied("You do not have the required module permission.")


def sync_module_permissions(*, using="default", **kwargs):
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType
    from django.db import router, transaction
    if not router.allow_migrate_model(using, Permission):
        return
    with transaction.atomic(using=using):
        for module in modules():
            ct, _ = ContentType.objects.db_manager(using).get_or_create(app_label=module.key, model=CONTENT_TYPE_MODEL)
            for action, label in module.actions:
                if Permission.objects.using(using).filter(content_type__app_label=module.key, codename=action).exclude(content_type=ct).exists():
                    raise ImproperlyConfigured(f"Permission identifier collision: {module.key}.{action}")
                Permission.objects.using(using).update_or_create(content_type=ct, codename=action,
                    defaults={"name": f"{label} {module.label}"})
