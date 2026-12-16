# FloodNav — Intelligent Flood Emergency Navigation System

**Final Year Project (FYP) | Bachelor of Computer Science**

FloodNav is an intelligent flood emergency navigation and response system designed to help citizens navigate safely during flood emergencies, identify hazardous areas, and access emergency assistance.

Accounts now have separate `ADMIN` and `CITIZEN` types on `UserProfile`, independent of dynamic administrative roles. Apply migration `0003_userprofile_account_type_and_more` before running the updated applications. Existing staff, superusers and administrative role/permission holders retain access; public registrations become citizens. See [Accounts API](docs/accounts-api.md) for the classification policy, response fields and superuser-only account-type endpoint. The React application routes these types to `/admin/dashboard` and `/citizen/dashboard` respectively.

## Project Overview

The system aims to provide safer navigation through flood-affected areas by combining real-time hazard reporting, intelligent route planning, offline map support, and emergency response features.

## Planned Features

- Interactive maps and flood hazard visualization
- Safe route calculation using Dijkstra's and A* algorithms
- Citizen flood and road hazard reporting
- Offline maps and navigation support
- Emergency SOS and location sharing
- Phone sensor-based emergency detection
- Administrative dashboard for hazard verification and management

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, Django |
| Database | SQL |
| Web Frontend | React, TypeScript |
| Mobile Application | React Native |
| Maps | OpenStreetMap, MapLibre |
| Routing Algorithms | Dijkstra, A* |

## Development Status

**Backend implemented: Accounts → Geography → Roads → Navigation**

The Django backend provides session-aware JWT authentication, module permissions, OSM geography/road imports, directed routing and OpenAPI documentation. Frontend/mobile integration and hazard verification remain separate future work.

## Project Team

Developed as a Final Year Project by a team of three Computer Science students.

## License

This project is intended for academic and research purposes. Licensing details will be added later.

---


## Installation and accounts setup

For Docker deployment with one Gunicorn worker, verified MySQL TLS, static files,
and Northflank runtime configuration, see [Northflank deployment](docs/northflank.md).

Use the existing virtual environment or create one, then install `requirements.txt`.
Copy `.env.example` to `.env` and set a strong SECRET_KEY and MySQL credentials (port 3306).
Configure SMTP and FRONTEND_DOMAIN/FRONTEND_PROTOCOL before enabling reset or activation emails.
DEBUG is parsed as a boolean. Set ALLOWED_HOSTS to your deployment hostnames.

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate
python manage.py init_roles
python manage.py createsuperuser
python manage.py runserver
```

Django's existing user table is preserved. Accounts migrations add profiles, refresh sessions and audit logs;
SimpleJWT adds blacklist tables. Back up MySQL before applying migrations. Existing tokens require login again.
`init_roles` is idempotent and preserves configured permissions. It provisions existing-user profiles and
Citizen membership for ungrouped nonstaff users. No default administrator password is created.

All authentication endpoints now use `/api/auth/`: Djoser registration at `users/`, login at `jwt/create/`,
refresh at `jwt/refresh/`, verify at `jwt/verify/`, current user at `users/me/`, password change at
`users/set_password/`, reset at `users/reset_password/` and confirm at `users/reset_password_confirm/`.
Activation/resend are available when enabled. Custom endpoints add logout, logout-all, sessions and effective
permissions. Send `Authorization: Bearer <access>`. Access tokens last 15 minutes and refresh tokens 7 days;
refresh rotates tokens and blacklists the previous token. Revoked sessions reject access tokens immediately.

Django Group/Permission provide module-level RBAC: hazards.view/create/update/delete, sos.view/create/update/delete,
and registered custom actions such as hazards.verify, sos.assign and sos.resolve. Module registration creates
Permission records automatically during migrate (or `sync_module_permissions`), independent of business tables.
Administrators assign only module grants through the existing role APIs and the grouped Group admin interface.
Internal Django permissions are retained. Citizen, Rescuer, Verifier and Emergency Coordinator start without
module grants; a newly created Administrator receives current module permissions once.
Object policies still enforce ownership/assignment, geography and allowed status separately.
Module services own cross-module business logic with atomic transactions and on-commit task scheduling.

See [module permission registration, usage and migration](docs/module-permissions.md). Migration 0002 is additive:
it translates known legacy grants while retaining groups and internal permissions. Review existing assignments
after migration because functional module grants span all APIs in that module. No URLs or auth flows change.

See [complete accounts API and permission integration guide](docs/accounts-api.md) for all routes, request bodies,
required permissions, role safeguards, public exceptions, cross-module service examples and migration risks.
OpenAPI, Swagger and ReDoc are now available at `/api/schema/`, `/api/docs/` and `/api/redoc/` for staff. The schema includes existing authentication APIs.

Run the isolated test suite without modifying application data:

```powershell
python manage.py test accounts --settings=core.test_settings
# Requires MySQL CREATE/DROP privileges; creates only test_floodnav_accounts.
python manage.py test accounts --settings=core.mysql_test_settings --noinput
python manage.py check
python manage.py makemigrations --check --dry-run
```

Production uses MySQL. core.test_settings uses in-memory SQLite; core.mysql_test_settings uses a separate MySQL
test database. Configure a shared cache (CACHE_LOCATION/CACHE_BACKEND, optional redis dependency) for rate limits
across workers. Keep secrets out of source control and never log request credentials. Schedule
`python manage.py flushexpiredtokens` daily in deployment infrastructure.


## Geography, Roads and Navigation backend

New apps follow the existing Django/DRF accounts architecture and retain MySQL. GeoJSON boundaries,
directed road imports, risk/closure controls, Dijkstra, admissible A*, Yen alternatives, graph caching,
parallel route batches, module RBAC and automated tests are implemented. No frontend/mobile code is changed.

Install the updated requirements, run `python manage.py migrate` and `python manage.py sync_module_permissions`.
Set OSM_USER_AGENT with your real contact before importing. Use a shared Redis cache for production workers.
Configure ALLOWED_HOSTS and exact CORS/CSRF origins in `.env`; `.env.example` documents all new settings.
Existing JWT, Djoser registration, activation, refresh rotation, logout and role policies remain in use.
Existing groups retain their grants: explicitly assign new geography/navigation/roads.import_network grants
through the existing roles API or grouped Group admin. No administrator password or public import access is added.

Import countries → provinces → districts → regions with `python manage.py import_geography --kind ... --location ...`,
then `python manage.py import_roads --region-id 1`. Public APIs start at `/api/geography/` and
`/api/navigation/routes/`; administration starts at `/api/admin/`. OSM attribution is included in spatial outputs.

The React citizen app now uses MapLibre maps, GPS/search/map-selected endpoints and the existing
routing services. Public map feeds are `/api/roads/conditions/` and `/api/roads/conditions/hazards/`;
`/api/roads/conditions/revision/` drives route recalculation, including closure expiration.
Imported conditions are explicitly unknown until assessed. Apply `roads.0002` before running the app.
Live verification used real Peshawar OSM data (334 nodes, 805 arcs); the test snapshot is never loaded
into the application database. See the guide below for migration details and verification commands.

See [installation, configuration, import examples, API contracts and hazard integration](docs/navigation-api.md)
for the complete backend guide. Validate all modules in order:

```powershell
python manage.py test accounts geography roads navigation --settings=core.test_settings --noinput
python manage.py test accounts geography roads navigation --settings=core.mysql_test_settings --noinput
python manage.py spectacular --settings=core.test_settings --validate --fail-on-warn --file schema.yaml
```


All API routes are registered centrally in `api/urls.py`; `core/urls.py` includes it once at `/api/`.
Open `http://localhost:8000/api/` for the browsable directory of all resource APIs, authentication,
custom actions, HTTP methods and documentation links. Replace `{pk}` placeholders with real record IDs.
Directory visibility does not grant access to protected APIs. Existing endpoint paths and reverse names
are retained, and module index URLs such as `/api/geography/` show a filtered directory.
