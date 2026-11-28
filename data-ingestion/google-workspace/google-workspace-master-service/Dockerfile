# Google Workspace master (SNX-70): reads Gmail and Google Calendar and writes bronze. Called by Airflow.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY *.py ./
COPY services ./services

# Run as an unprivileged user. The OAuth token file is mounted read-only at runtime, never baked into the image.
RUN useradd --create-home --uid 10001 master && chown -R master:master /app
USER master

EXPOSE 8000
# Liveness only: readiness (database, token file) is a separate route so an outage does not restart the container.
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"

# --factory: settings are validated inside the factory, so a bad config exits before the port opens.
CMD ["uvicorn", "--factory", "master_app:build_master_app_from_environment", "--host", "0.0.0.0", "--port", "8000"]
