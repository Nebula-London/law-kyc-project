FROM ubuntu:26.04 AS app

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LANG=C.UTF-8 PATH=/opt/venv/bin:$PATH STATIC_ROOT=/app/staticfiles DATA_DIR=/data

# Pango draws the PDFs. The fonts cover the scripts clients' names and addresses arrive in.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates tzdata python3 python3-venv \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 \
      fonts-noto-core fonts-droid-fallback \
 && rm -rf /var/lib/apt/lists/*

RUN useradd --uid 10001 --create-home app && mkdir -p /data /app && chown app:app /data

WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /opt/venv && pip install -r requirements.txt

COPY src/ .
COPY docker/entrypoint.sh /usr/local/bin/entrypoint
RUN chmod 755 /usr/local/bin/entrypoint && APP_ENV=demo python manage.py collectstatic --noinput -v0 \
 && chown -R app:app /app

USER app
VOLUME /data
EXPOSE 8000
ENTRYPOINT ["entrypoint"]
CMD ["web"]

FROM app AS test
USER root
COPY requirements-dev.txt pytest.ini ./
RUN pip install -r requirements-dev.txt && chown app:app /app/requirements-dev.txt /app/pytest.ini
USER app
ENV APP_ENV=test DATA_DIR=/tmp/data
ENTRYPOINT []
CMD ["pytest", "-q", "-n", "auto"]
