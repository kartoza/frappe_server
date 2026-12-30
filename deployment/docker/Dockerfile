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

# The bench-unit image's own build context, baked in here so this
# container can build/rebuild it itself via the Docker API (see
# benches.docker_client.build_bench_image) - it must never depend on an
# operator, or some external pipeline, having built it out-of-band first.
COPY deployment/bench_image /app/bench_image

EXPOSE 8000
