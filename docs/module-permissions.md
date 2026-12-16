# Module permissions

Authorization uses Django's standard Group, Permission and auth backend. No role/permission tables or custom
authorization backend are added. `accounts/module_permissions.py` is the code registry. Each module is represented
by a synthetic ContentType (`app_label=<module key>`, `model=module_permission`) and Permission rows whose
codenames are the actions. Django therefore recognizes `user.has_perm("hazards.view")` directly. These content
types are permission namespaces, not business tables. Do not delete these synthetic content types with
`remove_stale_contenttypes` or other database cleanup tools: deletion cascades to grants.

All module grants additionally require an active `ADMIN` account. The profile's `account_type` is separate
from Group membership: assigning a role never promotes a citizen, and an admin without the required grant
cannot access a module. Use `has_module_permission`/`require_module_permission` rather than `user.has_perm`
in application authorization so the account-type boundary is always enforced. See [Accounts API](accounts-api.md)
for superuser-only account-type changes and the existing-user migration policy.

## Modules

Each of accounts, roles, audit_logs, hazards, roads and sos has view, create, update and delete.
Additional grants are:

| Module | Extra actions |
|---|---|
| accounts | assign_roles, activate, deactivate |
| roles | manage_permissions |
| hazards | verify, reject |
| roads | close, reopen |
| sos | assign, resolve |

Having a grant does not expose an endpoint that the application does not implement (e.g. audit deletion).
Registering Hazards/SOS permissions does not create their business models or APIs.

## Register a new module

Declare it in settings (no model Meta permissions required):

```python
FLOODNAV_PERMISSION_MODULES = {
    "shelters": {"label": "Shelters", "actions": {"allocate": "Allocate"}},
}
```

Alternatively, call `register_module("shelters", "Shelters", actions={"allocate": "Allocate"})` from the
module's AppConfig.ready. Registration must happen during startup on every worker, never from API input.
Then run `python manage.py migrate` or `python manage.py sync_module_permissions`.
The sync command and post_migrate hook are idempotent. They create missing grants and refresh labels but do not
modify group assignments or delete any permissions. New modules appear in the existing `/api/permissions/`
response and Group admin automatically. `identifier` and `module` supplement the existing response fields.
Groups continue to receive permission IDs using `PUT /api/roles/{id}/permissions/`.
Keys/actions must be lowercase identifiers. Standard actions cannot be overridden. Conflicting registrations
or existing nonmodule permissions with the same app/action identifier fail rather than produce ambiguous grants.
Removing a registration hides and disables its actions in the module enforcement layer without deleting data.
Review/revoke its grants before deliberately reintroducing a formerly removed module key.

## DRF integration

```python
from accounts.permissions import ModulePermission

class HazardAttachmentViewSet(ModelViewSet):
    permission_classes = [ModulePermission]
    permission_module = "hazards"
    # All report, attachment and other hazard APIs use the same module key.
```

GET/HEAD/OPTIONS require view; POST create; PUT/PATCH update; DELETE delete.
APIView works without a model or queryset. Missing/unknown modules and actions deny access, including for
superusers. Authentication, active-account and `ADMIN` account-type checks are always enforced.

For a ViewSet action named verify, assign or resolve, register that custom action on its module and its name
is checked automatically. Unknown ViewSet actions never fall back to create/update. For a differently named
operation or a mixed GET/PUT action, declare an explicit mapping:

```python
permission_module = "hazards"
permission_action_map = {"confirm_report": "verify"}
# Example role configuration endpoint:
# permission_module = "roles"
# permission_action_map = {"permissions": {"GET": "view", "PUT": "manage_permissions"}}
```

Mappings are trusted view code and must never come from request parameters. For services use
`require_module_permission(actor, "hazards.verify")`. The core helper validates the identifier against the
registry before delegating to Django's `has_perm`; standard Django per-user permission caches apply. Fetch a
fresh User instance after changing grants if checking again within a long-lived process.

## Object scope and cross-module services

A module grant never establishes record ownership or geographic access. Combine ModulePermission with
PolicyPermission and PolicyQuerysetMixin, supplying trusted owner/assignee, area and writable-status rules.
The mixin derives the module/action grant automatically; service code passes an explicit module identifier to
`authorize_record`. Query filtering and object checks intersect ownership/access, areas and current status.
Absent scope configuration denies access, including for superusers. Validate owner/area/initial status explicitly
when creating records; a create request has no object to inspect yet.

For a verification service: lock the report in transaction.atomic(), check hazards.verify plus area/status scope,
update the report and dependent road risk internally, then schedule routing recalculation via transaction.on_commit().
This internal road-risk side effect requires no roads.update grant. A separately requested road closure must
check roads.close plus its own area/status rules. Keep business services in the relevant module, outside accounts.
Tests cover atomic rollback, commit callbacks, denial of independent road closure, and scoped API updates.

## Group admin and security

The existing Group admin URL displays checkboxes grouped by functional module, with only registry permissions.
Existing internal Django grants are invisible and preserved when saving. They are not deleted from Django's
Permission table. GroupAdmin uses roles.view/create/update/delete for its operations; the admin site still
requires an active staff account. Assigning grants additionally requires roles.manage_permissions.
Without that grant the permissions field is disabled. Submitted hidden/nonmodule IDs are rejected.

API and admin assignments use the same transactional service, lock user/group rows and audit permission changes.
Actors cannot change permissions of groups they belong to, even as superusers, and cannot delegate or remove
grants they do not possess. Role membership changes require accounts.assign_roles and prohibit self-assignment.
Existing direct and group permissions are considered when protecting privileged accounts' recovery information.
Administrator cannot be renamed/deleted; its accounts.view, accounts.assign_roles, roles.view, roles.update,
roles.manage_permissions recovery grants must be retained. Existing final-active-administrator protection remains.
User admin's internal Django permissions remain separate and must only be assigned to trusted operators;
module permissions do not grant access to Django UserAdmin or permission to set is_staff/is_superuser.

## Migration and rollout

1. Back up the database, then run `python manage.py migrate`.
2. Run `python manage.py init_roles` if initial groups/profiles need provisioning. Existing grants are preserved.
3. Review migrated role grants using the role API or Group admin. Use a superuser to bootstrap missing grants.
4. Assign business-module grants deliberately. New modules never auto-grant access to existing groups.

Migration 0002 creates only ContentType/Permission records and additions to existing membership tables.
It does not change auth tables' schema, delete internal permissions, rename groups, or alter users/passwords.
It maps legacy grants for each group and each user's direct permissions separately. For old compound checks,
all required legacy grants must be held by that same principal; combinations split across multiple groups/direct
grants need administrator review. This fails closed rather than leave sticky direct grants after role revocation.

| Previous requirement | Module grant |
|---|---|
| auth.view_user / add_user / change_user / delete_user | accounts.view / create / update / delete |
| accounts.manage_roles + auth.change_user + auth.view_group | accounts.assign_roles |
| accounts.activate_user / deactivate_user | accounts.activate / deactivate |
| auth.view_group OR auth.view_permission | roles.view |
| accounts.manage_roles + auth.add_group / change_group / delete_group | roles.create / update / delete |
| accounts.manage_permissions + auth.view_permission + auth.change_group | roles.manage_permissions |
| accounts.view_auditlog | audit_logs.view |
| hazards.verify_hazardreport / reject_hazardreport | hazards.verify / reject |
| roads.close_roadsegment / reopen_roadsegment | roads.close / reopen |
| sos.assign_rescuer / resolve_emergency | sos.assign / resolve |

Known HazardReport, RoadSegment and Emergency model CRUD grants are translated to their module CRUD equivalents.
Since module rights span multiple APIs, review those grants as an intentional change of scope. Internal Django
permissions remain effective for Django admin but no longer authorize module APIs on their own.
Migration rollback preserves the added records/grants (it is intentionally non-destructive); application rollback
must be coordinated with permission review. Subsequent registry sync never reruns legacy grant translation.
Existing `/api/` routes, Djoser serializers/JWT settings, payloads, sessions and pagination are unchanged.

Run `python manage.py test accounts --settings=core.test_settings` for isolated SQLite validation or
`python manage.py test accounts --settings=core.mysql_test_settings --noinput` for a separate MySQL test database.
