#!/usr/bin/env bash
set -euo pipefail

python manage.py migrate --noinput

# Normally done by buildCommand so cold starts stay short. Fall back to doing it here
# for services whose dashboard build command does not run collectstatic.
if [ ! -f staticfiles/staticfiles.json ]; then
  python manage.py collectstatic --noinput
fi

exec waitress-serve --listen="0.0.0.0:${PORT:-10000}" config.wsgi:application
