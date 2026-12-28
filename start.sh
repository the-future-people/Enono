#!/bin/sh
# Runs on every deploy: update the database, create the owner once, then serve.
set -e
python manage.py migrate --noinput
python manage.py create_owner
exec gunicorn enono.wsgi --bind "0.0.0.0:${PORT:-8000}" --workers "${WEB_CONCURRENCY:-2}" --threads 4 --no-control-socket --access-logfile -
