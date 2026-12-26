#!/bin/sh
set -e

case "$1" in
  web)
    # Only the web container migrates. The worker and scheduler wait until it is healthy.
    python manage.py migrate --noinput
    python manage.py seed_reference
    python manage.py bootstrap_admin
    [ "$SEED_DEMO" = "1" ] && python manage.py seed_demo
    exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers "${WEB_WORKERS:-3}" --threads "${WEB_THREADS:-4}" \
      --timeout 90 --max-requests 2000 --max-requests-jitter 200 --worker-tmp-dir /dev/shm --no-control-socket --access-logfile - \
      --access-logformat '%({x-forwarded-for}i)s "%(m)s %(U)s" %(s)s %(b)s %(M)sms'
    ;;
  worker)
    exec celery -A config worker --loglevel INFO --concurrency "${WORKER_CONCURRENCY:-3}" --max-tasks-per-child 200
    ;;
  beat)
    exec celery -A config beat --loglevel INFO
    ;;
  *)
    exec "$@"
    ;;
esac
