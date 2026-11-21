# Accounts API

All paths below start with `/api/v1/`. Authentication uses `Authorization: Bearer <access>`.
Send JSON bodies unless uploading media. Collections paginate as `{count, next, previous, results}` (50 per page).
Errors use `{error: {status: 403, details: {detail: "..."}}}`; validation details may be a dictionary or list.
401 means missing/expired/revoked credentials, 403 means insufficient permission, and 404 conceals inaccessible records.
Djoser may conceal unauthorized user operations with 404. Throttled requests return 429 and Retry-After.

## Authentication (Djoser and SimpleJWT)

| Method | Path | Body / result | Access |
|---|---|---|---|
| POST | auth/users/ | username, email, password; 201 user | Public |
| POST | auth/jwt/create/ | username, password, optional device_name; access + refresh | Public, 10/min per IP |
| POST | auth/jwt/refresh/ | refresh; new access + rotated refresh | Public, valid refresh required |
| POST | auth/jwt/verify/ | token; 200 if cryptographically valid | Public |
| GET/PATCH | auth/users/me/ | id, username, email, first_name, last_name | Own account |
| POST | auth/users/set_password/ | current_password, new_password; 204 | Authenticated |
| POST | auth/users/reset_password/ | email; 204 even if unknown | Public, 5/hour per IP |
| POST | auth/users/reset_password_confirm/ | uid, token, new_password; 204 | Public, 5/hour per IP |
| POST | auth/users/activation/ | uid, token; 204 | Public; activation email opt-in |
| POST | auth/users/resend_activation/ | email; 204 when enabled | Public, 5/hour per IP |
| POST | auth/logout/ | refresh; 204 | Own refresh token |
| POST | auth/logout-all/ | empty body; 204 | Revokes every own session |
| GET | auth/sessions/ | Paginated own sessions | Authenticated |
| DELETE | auth/sessions/{uuid}/ | 204, marks session revoked | Session owner |
| GET | auth/me/permissions/ | permissions: app.codename strings, roles: names | Authenticated |

Djoser remains the user lifecycle implementation. Its user collection and detail reads require `auth.view_user`,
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
| GET | roles/; roles/{id}/ | auth.view_group | id, name |
| POST | roles/ | accounts.manage_roles, auth.add_group | name |
| PATCH | roles/{id}/ | accounts.manage_roles, auth.change_group | name |
| DELETE | roles/{id}/ | accounts.manage_roles, auth.delete_group | 204 |
| GET/PUT | roles/{id}/permissions/ | accounts.manage_permissions, auth.view_permission, auth.change_group | PUT: permissions: [permission IDs] |
| GET | permissions/ | auth.view_permission | id, name, codename, app_label, model |
| GET/PUT | users/{id}/roles/ | accounts.manage_roles, auth.change_user, auth.view_group | PUT: roles: [group IDs] |
| GET | users/; users/{id}/ | auth.view_user | User fields plus read-only is_active |
| PATCH | users/{id}/ | auth.change_user | username, email, first_name, last_name |
| POST | users/{id}/activate/ | accounts.activate_user | 204 |
| POST | users/{id}/deactivate/ | accounts.deactivate_user | 204 and revoke sessions |
| GET | audit-logs/ | accounts.view_auditlog | actor, action, target_model, target_id, timestamp, metadata |

PUT assignment replaces the entire set; use an empty array to clear it. Unknown IDs return 400.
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

Use built-in Django Group and Permission. Every model receives standard add/view/change/delete permissions.
Declare workflow permissions in each module model's `Meta.permissions`, then run migrations. For example:

```python
class Meta:
    permissions = [("verify_hazardreport", "Verify hazard reports"),
                   ("reject_hazardreport", "Reject hazard reports")]
```

Roads can declare close_roadsegment/reopen_roadsegment; SOS can declare assign_rescuer/resolve_emergency.
The permission endpoint queries all Permission records; new module permissions appear after migrate/post_migrate.
No role-to-module permission matrix is hardcoded. Administrators configure assignments using IDs from this endpoint.
`init_roles` creates Citizen, Rescuer, Verifier, Emergency Coordinator and Administrator. It seeds Administrator
with current auth/accounts permissions once, leaving other groups empty until module permissions are configured.
Reruns preserve all customized role permissions. It also backfills profiles and gives ungrouped, nonstaff,
non-superuser existing accounts Citizen membership. It does not remove any existing roles.

Use `accounts.permissions.ModelPermissions` for model-level API checks (including GET view permission).
For objects use `PolicyQuerysetMixin` + `PolicyPermission` and define permission, ownership or assignment,
authorized areas, and writable statuses. These policies do not bypass scope for superusers.
Missing ownership/access, area or permission configuration denies access; missing writable statuses denies writes.
`policy_area_ids(request)` must derive trusted area assignments from the module database, never request parameters.
For a citizen's hazard edit set policy_owner_field="reporter_id", policy_area_field="district_id",
policy_permission="hazards.change_hazardreport", policy_statuses=("pending",).
For a rescuer use policy_assignee_field="rescuer_id" and the SOS model permission.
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
        permission="hazards.verify_hazardreport",
        area_field="district_id", area_ids=authorized_district_ids(actor),
        access_filter=verifier_scope(actor), statuses=("pending",))
    report.status = "verified"
    report.save(update_fields=["status"])
    update_road_risk_from_verified_hazard(report)  # internal service, not a public road edit
    transaction.on_commit(lambda: recalculate_routing_cache.delay(report.pk))
```

The internal road risk service must be callable only from validated workflows and must not be exposed as
an unchecked public API. Independently requested road closures require roads.close_roadsegment and their own
area/status policy. Background tasks receive record IDs, not tokens. Recheck authorization under row locks for
status-dependent writes. Use an outbox if reliable task dispatch across broker failure is required.
Hazard, road and SOS apps do not yet exist here; the accounts tests exercise the policy and transactional
side-effect contract using database fixture records without adding those business tables.

## Deployment and migration notes

The existing auth.User is retained because its MySQL migrations are already applied. Switching AUTH_USER_MODEL
would require a separately planned data migration and is intentionally avoided. Accounts 0001 only adds
UserProfile/UserSession/AuditLog; SimpleJWT's supplied migrations add its blacklist tables. Back up MySQL before
migrating: MySQL DDL is not generally transactional. No existing migration is edited and no table is dropped.
Old tokens without sid require a fresh login. The former /auth/ Djoser mount moves to /api/v1/auth/;
update clients accordingly. No legacy duplicate auth mount is kept.
Use a private HTTPS frontend for reset/activation links. Never record Authorization headers, request bodies,
passwords or tokens in proxy/application logs. Keep DEBUG=False outside local development.
Use a shared cache for production rate limits (Redis support needs the optional redis package); the default
local cache supports development only and DRF throttles are best-effort, not a distributed lockout mechanism.
Configure trusted reverse-proxy forwarding explicitly; do not trust arbitrary forwarded IP headers.
Run `python manage.py flushexpiredtokens` daily through your deployment scheduler. Retain/reap expired session
and audit metadata according to your operational retention policy. Audit entries deliberately contain IDs,
field names and action names, never passwords/tokens or submitted personal values.
