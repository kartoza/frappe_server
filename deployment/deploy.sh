#!/usr/bin/env bash
# Build every image this platform needs and bring the stack up.
#
# Exists because `docker compose build` alone silently skips the
# bench-unit image (see the "build-only" profile on the `bench` service
# in docker-compose.yml) - a gap that's already caused a bench creation
# to fail on staging with "pull access denied for frappe-platform/bench"
# because nothing had ever built it there.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

docker compose build
docker compose build bench
docker compose up -d
docker compose ps
