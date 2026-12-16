# Accounts API

All paths below start with `/api/`. Authentication uses `Authorization: Bearer <access>`.
Send JSON bodies unless uploading media. Collections paginate as `{count, next, previous, results}` (default 50, `?page=2&page_size=10`, maximum 100).
Errors use `{error: {status: 403, details: {detail: "..."}}}`; validation details may be a dictionary or list.
401 means missing/expired/revoked credentials, 403 means insufficient permission, and 404 conceals inaccessible records.
Djoser may conceal unauthorized user operations with 404. Throttled requests return 429 and Retry-After.

## Authentication (Djoser and SimpleJWT)

### Account types and dashboards

`UserProfile.account_type` is `ADMIN` or `CITIZEN`. It is independent of Django Groups (dynamic administrative roles), module grants and `is_staff` (Django site access). Public registration always creates a citizen; it rejects account type, profile, role, permission and staff/superuser fields. New users created through trusted Django code with `is_staff` or `is_superuser` start as admins. Superusers always retain effective `ADMIN` recovery access.

Login and refresh responses include `{access, refresh, account_type, roles, permissions}`. Both `GET auth/users/me/` and `GET auth/me/permissions/` return current `account_type`, role names and effective module identifiers, for example:

```json
{"account_type":"ADMIN","roles":["Custom dispatch team"],"permissions":["accounts.view","roads.view"]}
```

Citizens receive their stored role names for transparency and an empty effective `permissions` list. Existing grants remain stored but confer no administrative access. Every module API and service requires an active `ADMIN` account **and** its existing module grant. Account type alone grants no module permissions. Django's native admin and API documentation additionally retain the existing staff requirement. Public read-only geography/navigation APIs remain public.

The frontend sends admins to `/admin/dashboard` and citizens to `/citizen/dashboard` after login. Both share the existing rotating JWTs, per-device sessions, password recovery, activation and logout. The frontend restores sessions from the tab's stored refresh token, loads the current profile/access metadata, and revalidates on window focus. Account types and grants are checked against the database; stale token claims never authorize administrative access.

`PATCH/PUT auth/users/me/` and administrative user updates reject `account_type`, `roles`, `permissions` and other privileged fields. A role assignment never changes the account type.

Only an active superuser may call **`PUT users/{id}/account-type/`** with `{"account_type":"ADMIN"}` or `{"account_type":"CITIZEN"}`. It returns access metadata, audits the change, revokes all target sessions, rejects self-changes and superuser demotion, and retains final-administrator safeguards. Existing roles and permissions are preserved. Administrative module access additionally requires assigned permissions; existing assignments are preserved during promotion. No ordinary module permission authorizes account-type changes.

Migration `0003_userprofile_account_type_and_more` adds a database constraint and classifies existing users once: staff, superusers, holders of non-Citizen roles or any direct/group permissions become admins; remaining users become citizens. Missing profiles are created. Groups and permission records are preserved. Review existing role memberships when rolling out, then run `python manage.py migrate` before serving the updated backend/frontend. Later role changes never reclassify accounts.

| Method | Path | Body / result | Access |
|---|---|---|---|
| POST | auth/users/ | username, email, password; 201 user | Public |
| POST | auth/jwt/create/ | username, password, optional device_name; access + refresh | Public, 10/min per IP |
| POST | auth/jwt/refresh/ | refresh; new access + rotated refresh | Public, valid refresh required |
| POST | auth/jwt/verify/ | token; 200 if cryptographically valid | Public |
| GET/PATCH | auth/users/me/ | id, username, email, first_name, last_name; read-only account_type, roles, permissions | Own account |
| POST | auth/users/set_password/ | current_password, new_password; 204 | Authenticated |
| POST | auth/users/reset_password/ | email; 204 even if unknown | Public, 5/hour per IP |
| POST | auth/users/reset_password_confirm/ | uid, token, new_password; 204 | Public, 5/hour per IP |
| POST | auth/users/activation/ | uid, token; 204 | Public; activation email opt-in |
| POST | auth/users/resend_activation/ | email; 204 when enabled | Public, 5/hour per IP |
| POST | auth/logout/ | refresh; 204 | Own refresh token |
| POST | auth/logout-all/ | empty body; 204 | Revokes every own session |
| GET | auth/sessions/ | Paginated own sessions | Authenticated |
| DELETE | auth/sessions/{uuid}/ | 204, marks session revoked | Session owner |
| GET | auth/me/permissions/ | account_type, permissions: app.codename strings, roles: names | Authenticated |
| PUT | users/{id}/account-type/ | account_type; returns account_type, roles, permissions | Superuser only |

Djoser remains the user lifecycle implementation. Its user collection and detail reads require `accounts.view`,
except a user's own detail. Writes to other accounts must use the audited administrative endpoints below.
Djoser account deletion is disabled so it cannot bypass administrator protection. Its built-in username
change/reset actions remain available using Djoser's existing current-password/email-token validation.
No parallel registration, login, password change or password reset implementation exists.

Registration rejects privileged fields (`is_staff`, `is_superuser`, `is_active`, `groups`, `roles`, `user_permissions`).
Profile updates accept only the listed user fields. UserProfile is provisioned automatically; its media and language
fields are available to module code but do not have an additional public upload endpoint.
Passwords use Django's configured validators. Password change/reset and deactivation revoke sessions.
Access lifetime is 15 minutes; each rotated refresh expires in 7 days (sliding refresh lifetime).
Clients must replace their refresh token after every rotation and serialize refresh requests per device.
Logout and session revocation reject associated access tokens immediately, even before JWT expiration.
The verify endpoint checks token validity; protected endpoints additionally enforce active user/session state.
Session records store JTI only. OutstandingToken.token is cleared in the same issuing transaction;
no raw refresh token is retained in the database by this integration.

## Administrative APIs

| Method | Path | Required permission(s) | Body / result |
|---|---|---|---|
| GET | roles/; roles/{id}/ | roles.view | id, name |
| POST | roles/ | roles.create | name |
| PATCH | roles/{id}/ | roles.update | name |
| DELETE | roles/{id}/ | roles.delete | 204 |
| GET | roles/{id}/permissions/ | roles.view | Assigned module permissions |
| PUT | roles/{id}/permissions/ | roles.manage_permissions | permissions: [permission IDs] |
| GET | permissions/ | roles.view | id, name, codename, app_label, model, identifier, module |
| GET | users/{id}/roles/ | accounts.view | Assigned groups |
| PUT | users/{id}/roles/ | accounts.assign_roles | roles: [group IDs] |
| GET | users/; users/{id}/ | accounts.view | User fields plus read-only is_active |
| PATCH | users/{id}/ | accounts.update | username, email, first_name, last_name |
| POST | users/{id}/activate/ | accounts.activate | 204 |
| POST | users/{id}/deactivate/ | accounts.deactivate | 204 and revoke sessions |
| GET | audit-logs/ | audit_logs.view | actor, action, target_model, target_id, timestamp, metadata |

PUT permission assignment replaces only module grants; hidden internal Django grants are retained.
An empty permissions array clears module grants only. Unknown/nonmodule IDs return 400.
PUT role assignment replaces the user's groups as before.
Role renames/deletions, membership, permission changes and activation changes are transactional and audited.
Changes to one's own memberships or permissions of one's own groups are denied, including for superusers.
Non-superusers may delegate/remove only permissions they currently possess and cannot edit superusers.
Editing another user's recovery email also requires authority over that user's direct and group permissions;
staff accounts additionally require a staff actor. No API accepts password hashes, staff or superuser flags.
Administrator is a reserved group name: it cannot be deleted/renamed and must retain recovery permissions.
The final active superuser/Administrator member cannot be deactivated or lose their administrator membership.
Locks serialize these administrative API mutations; direct SQL and Django shell remain trusted operator access.
No write API is exposed for audit logs.

## Dynamic modules and object policies

Use Django Group and Permission with the dedicated module registry. Permissions describe functional modules,
not models. Every module receives view/create/update/delete and can register additional actions.
See [module permission setup and migration guide](module-permissions.md) for registration, DRF integration,
Group admin, legacy-grant mapping, and extension examples.
`init_roles` preserves all existing groups and grants. A newly created Administrator gets registered module
permissions once; other new roles start empty. New modules never silently grant access to existing roles.
Use `accounts.permissions.ModulePermission` for method/action-level checks. Set permission_module on the view.
The older ModelPermissions import is retained as an alias with module semantics; it never checks model grants.
For objects use `PolicyQuerysetMixin` + `PolicyPermission` and define permission, ownership or assignment,
authorized areas, and writable statuses. These policies do not bypass scope for superusers.
Missing ownership/access, area or permission configuration denies access; missing writable statuses denies writes.
`policy_area_ids(request)` must derive trusted area assignments from the module database, never request parameters.
For an administrative reporter's hazard edit set policy_owner_field="reporter_id", policy_area_field="district_id",
policy_permission="hazards.update", policy_statuses=("pending",).
For a rescuer use policy_assignee_field="rescuer_id" and the SOS module permission.
These module policies require `ADMIN` accounts. Any future citizen reporting API needs its own explicit public/owner policy.
For verifier access to others' reports, omit ownership and supply a trusted `policy_access_filter(request)` returning
an explicit Django Q filter. This scope still intersects the authorized areas and permitted statuses.
The same `accessible_records` and `authorize_record` functions must be used in module services and APIs.
Creation has no existing object to inspect: module serializers/services must validate the intended area, initial
status and ownership before creating a record. Never allow clients to set an arbitrary owner or assignee.

Keep hazard/road/SOS services in those apps. A hazard service should follow this pattern:

```python
@transaction.atomic
def verify_hazard(*, actor, report_id):
    report = HazardReport.objects.select_for_update().get(pk=report_id)
    authorize_record(HazardReport.objects.all(), report, actor,
        permission="hazards.verify",
        area_field="district_id", area_ids=authorized_district_ids(actor),
        access_filter=verifier_scope(actor), statuses=("pending",))
    report.status = "verified"
    report.save(update_fields=["status"])
    update_road_risk_from_verified_hazard(report)  # internal service, not a public road edit
    transaction.on_commit(lambda: recalculate_routing_cache.delay(report.pk))
```

The internal road risk service must be callable only from validated workflows and must not be exposed as
an unchecked public API. Independently requested road closures require roads.close and their own
area/status policy. Background tasks receive record IDs, not tokens. Recheck authorization under row locks for
status-dependent writes. Use an outbox if reliable task dispatch across broker failure is required.
Hazard, road and SOS apps do not yet exist here; the accounts tests exercise the policy and transactional
side-effect contract using database fixture records without adding those business tables.

## Deployment and migration notes

The existing auth.User is retained because its MySQL migrations are already applied. Switching AUTH_USER_MODEL
would require a separately planned data migration and is intentionally avoided. Accounts 0001 only adds
UserProfile/UserSession/AuditLog; SimpleJWT's supplied migrations add its blacklist tables. Back up MySQL before
migrating: MySQL DDL is not generally transactional. No existing migration is edited and no table is dropped.
Old tokens without sid require a fresh login. The former /auth/ Djoser mount moves to /api/auth/;
update clients accordingly. No legacy duplicate auth mount is kept.
Use a private HTTPS frontend for reset/activation links. Never record Authorization headers, request bodies,
passwords or tokens in proxy/application logs. Keep DEBUG=False outside local development.
Use a shared cache for production rate limits (Redis support needs the optional redis package); the default
local cache supports development only and DRF throttles are best-effort, not a distributed lockout mechanism.
Configure trusted reverse-proxy forwarding explicitly; do not trust arbitrary forwarded IP headers.
Run `python manage.py flushexpiredtokens` daily through your deployment scheduler. Retain/reap expired session
and audit metadata according to your operational retention policy. Audit entries deliberately contain IDs,
field names and action names, never passwords/tokens or submitted personal values.
