# Northflank deployment

Use a combined service with this repository as the build context, `/Dockerfile`
as the Dockerfile, one instance, and 256 MB RAM. Expose **HTTP port 8000** publicly;
Northflank handles public HTTPS. The image uses Python 3.13, runs as a non-root
user, and starts Gunicorn on `0.0.0.0:8000` with one synchronous worker and one
thread. Do not set `WEB_CONCURRENCY` or override the command to add workers.

## Runtime variables

Enter these in Northflank runtime variables or a linked secret group. Do not
paste the local `.env` wholesale: it overrides the small-memory routing defaults.
No application secrets or database access are needed during the Docker build.

| Variable | Production value |
| --- | --- |
| `SECRET_KEY` | Required: a long, random, private Django secret |
| `ALLOWED_HOSTS` | Required: exact API hostnames, comma separated, without schemes or paths |
| `DB_NAME`, `DB_USER`, `DB_PASSWORD` | Required: managed MySQL credentials |
| `DB_HOST`, `DB_PORT` | Required: database hostname matching its TLS certificate, and port |
| `DB_SSL_MODE` | `VERIFY_IDENTITY` (container default) |
| `DB_SSL_CA` | Optional: mounted CA file path; defaults to `/etc/ssl/certs/ca-certificates.crt` |
| `CORS_ALLOWED_ORIGINS` | Exact frontend origins, e.g. `https://your-frontend.example.com` |
| `CSRF_TRUSTED_ORIGINS` | Exact trusted HTTPS frontend and API origins, comma separated |
| `FRONTEND_DOMAIN` | Frontend hostname, without scheme |
| `FRONTEND_PROTOCOL` | `https` |
| `EMAIL_BACKEND` | `django.core.mail.backends.smtp.EmailBackend` |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | Your SMTP service credentials |
| `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `DEFAULT_FROM_EMAIL` | SMTP provider settings; enable only one TLS/SSL mode |
| `OSM_USER_AGENT` | Identifying application/contact string before OSM imports |
| `CACHE_LOCATION` | Optional external Redis URL; recommended for shared throttling/OSM locks |

For a private database CA, upload the provider's PEM certificate as a Northflank
secret file (e.g. `/run/secrets/mysql-ca.pem`) and set `DB_SSL_CA` to that path.
Certificates and private keys are excluded from the Docker build context. Use
the provider's DNS hostname, not an IP address or alias absent from its certificate.
TLS failures stop database operations; never use `DISABLED` as a production fix.
`DB_CONNECT_TIMEOUT=10` and `DB_CONN_MAX_AGE=0` are the defaults, closing idle
request connections. Local MySQL retains its existing behavior with no TLS mode set.

`DJANGO_SETTINGS_MODULE=core.production_settings` is set by the image. Production
forces `DEBUG=False`, secure cookies, and trusts `X-Forwarded-Proto` from the
Northflank proxy. HTTPS redirects default on. For plain HTTP container testing or
an HTTP health probe, set `SECURE_SSL_REDIRECT=False`; secure cookies still require
HTTPS. Keep `ALLOWED_HOSTS` restricted to actual hosts. Use a TCP readiness probe
on port 8000 to avoid host/HTTPS redirect issues.

## Static files, migrations and first deployment

`collectstatic --noinput` runs during image build with a disposable build-only
secret. WhiteNoise serves the compressed, hashed admin and DRF static assets
from `STATIC_ROOT=/app/staticfiles` in the running container.

By default the entrypoint runs `python manage.py migrate --noinput` before
Gunicorn starts. A failed migration prevents server startup. Back up existing
databases before deployment. For multiple instances or controlled releases, set
`RUN_MIGRATIONS=false` on the service and run a Northflank migration job using the
same image and runtime secrets **before releasing** the new application:

```sh
python manage.py migrate --noinput
```

Set `RUN_MIGRATIONS=false` on that job too, to avoid running twice through the
entrypoint. Keep migration jobs serialized; never migrate inside the image build.
After the first migration, run these once in the service shell or a separate job:

```sh
python manage.py init_roles
python manage.py createsuperuser
```

Schedule `python manage.py flushexpiredtokens` daily. Uploaded media and `.osm-cache`
are ephemeral; use persistent storage or object storage for durable uploads.
WhiteNoise serves static assets only; configure separate media serving if needed.

## Memory budget

The production defaults use `ROUTING_EXECUTOR=thread`,
`ROUTING_PARALLEL_WORKERS=1`, `ROUTING_BATCH_MAX=2`, and `ROUTING_GRAPH_TTL=0`.
This avoids process pools and retained serialized graph snapshots. Small local
caches retain at most 64 entries when Redis is absent; rate limits then reset
on restarts. Numerical libraries use one thread and Gunicorn recycles the worker
after roughly 500 requests. The master does not preload the application.

256 MB remains a tight budget for geospatial work. Large routing graphs, region
imports and OSMnx downloads can exceed it even with one worker; perform imports
in a separate job with more RAM, start with small regions, and monitor peak RSS
under representative routing traffic before relying on this tier. Worker
recycling cannot cap peak request memory. The 120-second Gunicorn timeout can
terminate long imports, another reason to run imports as jobs.

## Verification and local development

```sh
docker build -t floodnav .
docker run --rm --env-file .env.production -p 8000:8000 floodnav
# Production configuration checks (inside the deployed container):
python manage.py check --deploy
python manage.py migrate --check
# Confirms that the live database session negotiated TLS:
python manage.py shell -c "from django.db import connection; c=connection.cursor(); c.execute(\"SHOW SESSION STATUS LIKE 'Ssl_cipher'\"); print(c.fetchone())"
```

Create `.env.production` privately with the production variables above. For local
HTTP Docker testing set `SECURE_SSL_REDIRECT=False`. A nonempty `Ssl_cipher`
confirms encryption; the configured `VERIFY_IDENTITY` mode also requires CA and
hostname verification at connection time.

The existing Windows/local workflow stays the same: install `requirements.txt`,
copy `.env.example` to `.env`, configure local MySQL, then run migrations and
`python manage.py runserver`. It uses `core.settings`, including the existing
debug toolbar and local routing defaults. Gunicorn is used only in Linux/Docker.

References: [Northflank Django deployment](https://northflank.com/guides/how-to-deploy-a-django-project),
[migration jobs](https://northflank.com/docs/v1/application/release/run-migrations),
[WhiteNoise configuration](https://whitenoise.readthedocs.io/en/stable/django.html),
[mysqlclient TLS options](https://github.com/PyMySQL/mysqlclient/blob/main/doc/user_guide.rst).
