# FloodNav — Intelligent Flood Emergency Navigation System

**Final Year Project (FYP) | Bachelor of Computer Science**

FloodNav is an intelligent flood emergency navigation and response system designed to help citizens navigate safely during flood emergencies, identify hazardous areas, and access emergency assistance.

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

🚧 **Under Development — Initial Setup**

The project is currently in its early development phase. Features, documentation, and installation instructions will be added progressively.

## Project Team

Developed as a Final Year Project by a team of three Computer Science students.

## License

This project is intended for academic and research purposes. Licensing details will be added later.

---


## Installation and accounts setup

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

All authentication endpoints now use `/api/v1/auth/`: Djoser registration at `users/`, login at `jwt/create/`,
refresh at `jwt/refresh/`, verify at `jwt/verify/`, current user at `users/me/`, password change at
`users/set_password/`, reset at `users/reset_password/` and confirm at `users/reset_password_confirm/`.
Activation/resend are available when enabled. Custom endpoints add logout, logout-all, sessions and effective
permissions. Send `Authorization: Bearer <access>`. Access tokens last 15 minutes and refresh tokens 7 days;
refresh rotates tokens and blacklists the previous token. Revoked sessions reject access tokens immediately.

Django Group/Permission provide dynamic RBAC. New model/custom permissions appear after migrations, and
administrators configure group permissions through the API. Citizen, Rescuer, Verifier and Emergency Coordinator
start without module grants; Administrator receives auth/accounts permissions on first initialization.
Object policies intersect model permission, ownership/assignment, geography and allowed status. Module services
own cross-module business logic and use atomic transactions plus on-commit task scheduling.

See [complete accounts API and permission integration guide](docs/accounts-api.md) for all routes, request bodies,
required permissions, role safeguards, public exceptions, cross-module service examples and migration risks.
No API documentation generator was configured in the original project; the guide documents this API directly.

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
