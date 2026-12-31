# Build from the repository root: docker build -f infra/deploy/api.Dockerfile .
FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/infra/deploy:/app/apps/api/src \
    DJANGO_SETTINGS_MODULE=settings_deploy
WORKDIR /app

COPY apps/api/requirements.lock apps/api/requirements.lock
COPY infra/deploy/requirements-deploy.lock infra/deploy/requirements-deploy.lock
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: \
        -r apps/api/requirements.lock \
    && pip install --no-cache-dir --require-hashes --no-deps --only-binary :all: \
        -r infra/deploy/requirements-deploy.lock \
    && useradd --uid 10001 --create-home app \
    && install -d -o app -g app -m 700 /seed

COPY apps/api/src apps/api/src
COPY scripts/dev/identity_server.py scripts/dev/identity_server.py
COPY infra/deploy/*.py infra/deploy/
COPY tests/integration/vs001_session/developer_postgres.py tests/integration/vs001_session/live_smoke.py \
     tests/integration/vs001_session/

USER app
EXPOSE 8000
CMD ["gunicorn", "wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "2", "--access-logfile", "-"]
