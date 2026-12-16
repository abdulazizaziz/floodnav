#!/bin/sh
set -eu

# Fail before starting the server if migration fails. Disable when using a release job.
if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
    python manage.py migrate --noinput
fi
exec "$@"
