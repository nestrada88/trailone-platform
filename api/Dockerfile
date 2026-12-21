# Release line and Debian release pinned; patch updates still apply on rebuild.
FROM python:3.11-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Exact versions with hashes (generated from requirements.txt; see README).
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

# Unprivileged runtime user. The application files stay owned by root, so the
# process can read but not modify them; temporary output goes to /tmp.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin trailone

COPY app ./app

USER 10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/v1/gpx/health/live', timeout=4).status == 200 else 1)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
