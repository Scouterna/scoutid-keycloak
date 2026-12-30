#!/usr/bin/env bash
# ScoutID demo: the e2e dev stack (the real image, the chart's realm config, a mock Scoutnet and a
# fake e-ID provider) plus a small demo service to log in to. Demo only; everything in it is fake.
#
#   demo/run.sh up       start (about 2-3 minutes the first time), then open http://localhost:8399
#   demo/run.sh reload   restart Keycloak after a jar or chart change (about 1 minute)
#   demo/run.sh down     stop and remove everything
#
# Environment, all optional (see demo/README.md):
#   PROVIDER_JAR, THEME_JAR   try locally built jars instead of the image's released ones
#   SCOUTID_HELM_DIR          chart checkout (default: ../scoutid-keycloak-helm)
#   KEYCLOAK_PORT (8380), SCOUTNET_PORT (8391), DEMO_PORT (8399), COMPOSE_PROJECT_NAME (scoutid-demo)
set -euo pipefail

DEMO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$DEMO")"
export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-scoutid-demo}"
export KEYCLOAK_PORT="${KEYCLOAK_PORT:-8380}" SCOUTNET_PORT="${SCOUTNET_PORT:-8391}"
# The test clients redirect to E2E_REDIRECT_PORT: the demo service listens there.
export E2E_REDIRECT_PORT="${DEMO_PORT:-8399}"
app="$COMPOSE_PROJECT_NAME-app"

start_app() {
  docker rm -f "$app" >/dev/null 2>&1 || true
  docker run -d --name "$app" --network host \
    -v "$DEMO/app.py:/app.py:ro" \
    -e KC_URL="http://localhost:$KEYCLOAK_PORT" -e SCOUTNET_URL="http://localhost:$SCOUTNET_PORT" -e PORT="$E2E_REDIRECT_PORT" \
    python:3.12-alpine python -u /app.py >/dev/null
  for _ in $(seq 60); do
    curl -sf "http://localhost:$E2E_REDIRECT_PORT/" >/dev/null && break
    sleep 2
  done
  docker logs "$app" 2>&1 | tail -n 2
  echo ">> demo: http://localhost:$E2E_REDIRECT_PORT   (Keycloak: http://localhost:$KEYCLOAK_PORT)"
}

case "${1:-up}" in
  up)
    "$ROOT/e2e/run.sh" dev up
    start_app
    ;;
  reload)
    "$ROOT/e2e/run.sh" dev reload
    start_app
    ;;
  down)
    docker rm -f "$app" >/dev/null 2>&1 || true
    "$ROOT/e2e/run.sh" down
    ;;
  *)
    echo "usage: demo/run.sh up|reload|down" >&2
    exit 2
    ;;
esac
