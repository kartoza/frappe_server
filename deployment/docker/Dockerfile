# Build context is the repo root (see deployment/docker-compose.yml) so
# this stage can reach into api/ for the Django project.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# git is needed to list a catalog app's real branches (`git ls-remote`) when
# adding it, not just to run migrations/etc.
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

COPY api/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY api/ .

EXPOSE 8000
