from django.db import migrations

SPECS = {
    "accounts": ("view", "create", "update", "delete", "assign_roles", "activate", "deactivate"),
    "roles": ("view", "create", "update", "delete", "manage_permissions"),
    "audit_logs": ("view", "create", "update", "delete"),
    "hazards": ("view", "create", "update", "delete", "verify", "reject"),
    "roads": ("view", "create", "update", "delete", "close", "reopen"),
    "sos": ("view", "create", "update", "delete", "assign", "resolve"),
}
# Alternatives are OR; each tuple is an AND of previously required permissions.
LEGACY = {
    "accounts.view": [("auth.view_user",)],
    "accounts.create": [("auth.add_user",)],
    "accounts.update": [("auth.change_user",)],
    "accounts.delete": [("auth.delete_user",)],
    "accounts.assign_roles": [("accounts.manage_roles", "auth.change_user", "auth.view_group")],
    "accounts.activate": [("accounts.activate_user",)],
    "accounts.deactivate": [("accounts.deactivate_user",)],
    "roles.view": [("auth.view_group",), ("auth.view_permission",)],
    "roles.create": [("accounts.manage_roles", "auth.add_group")],
    "roles.update": [("accounts.manage_roles", "auth.change_group")],
    "roles.delete": [("accounts.manage_roles", "auth.delete_group")],
    "roles.manage_permissions": [("accounts.manage_permissions", "auth.view_permission", "auth.change_group")],
    "audit_logs.view": [("accounts.view_auditlog",)],
    "hazards.verify": [("hazards.verify_hazardreport",)],
    "hazards.reject": [("hazards.reject_hazardreport",)],
    "roads.close": [("roads.close_roadsegment",)],
    "roads.reopen": [("roads.reopen_roadsegment",)],
    "sos.assign": [("sos.assign_rescuer",)],
    "sos.resolve": [("sos.resolve_emergency",)],
}
for module, model in (("hazards", "hazardreport"), ("roads", "roadsegment"), ("sos", "emergency")):
    for old, new in (("view", "view"), ("add", "create"), ("change", "update"), ("delete", "delete")):
        LEGACY[f"{module}.{new}"] = [(f"{module}.{old}_{model}",)]


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    Group = apps.get_model("auth", "Group")
    from django.conf import settings
    User = apps.get_model(settings.AUTH_USER_MODEL)
    created = {}
    for module, actions in SPECS.items():
        ct, _ = ContentType.objects.using(db).get_or_create(app_label=module, model="module_permission")
        for action in actions:
            if Permission.objects.using(db).filter(content_type__app_label=module, codename=action).exclude(content_type=ct).exists():
                raise RuntimeError(f"Module permission identifier collision: {module}.{action}")
            perm, _ = Permission.objects.using(db).get_or_create(content_type=ct, codename=action,
                defaults={"name": f"{action.replace('_', ' ').title()} {module.replace('_', ' ').title()}"})
            created[f"{module}.{action}"] = perm.pk
    for principals, relation in ((Group.objects.using(db).all(), "permissions"),
                                 (User.objects.using(db).all(), "user_permissions")):
        for principal in principals.iterator():
            grants = getattr(principal, relation)
            old = {f"{app}.{code}" for app, code in grants.values_list("content_type__app_label", "codename")}
            additions = [created[new] for new, alternatives in LEGACY.items()
                         if any(set(required).issubset(old) for required in alternatives)]
            grants.add(*additions)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial"), ("auth", "0012_alter_user_first_name_max_length")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
