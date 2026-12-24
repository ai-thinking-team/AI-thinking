#!/usr/bin/env bash
set -euo pipefail

python manage.py migrate --noinput

# The person who runs the site: opens /admin/, for example to give a learner a new password.
# Fails harmlessly when the account exists already.
if [ -n "${DJANGO_SUPERUSER_USERNAME:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  DJANGO_SUPERUSER_EMAIL="${DJANGO_SUPERUSER_EMAIL:-}" python manage.py createsuperuser --noinput || true
fi

# Normally done by buildCommand so cold starts stay short. Fall back to doing it here
# for services whose dashboard build command does not run collectstatic.
if [ ! -f staticfiles/staticfiles.json ]; then
  python manage.py collectstatic --noinput
fi

exec waitress-serve --listen="0.0.0.0:${PORT:-10000}" config.wsgi:application
