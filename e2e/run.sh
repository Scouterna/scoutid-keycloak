#!/usr/bin/env bash
# Build the ScoutID image, start the e2e environment, run the suite, tear down.
# Used locally and in CI. Extra arguments go to the test runner, e.g.  ./run.sh -k claims
#
#   run.sh [args]        full clean run: build, start, configure, test, tear down (CI)
#   run.sh up            build, start and configure, then leave it running
#   run.sh test [args]   only the tests, against the running stack (tests reset their own state);
#                        names (module, class or test) run just those
#   run.sh dev up        local fast loop: released image, jars and chart config mounted, left running
#   run.sh dev reload    restart Keycloak with the current jars, re-apply changed realm config
#   run.sh down          remove the stack
#
# Environment (all optional):
#   SCOUTID_IMAGE      test this image instead of building docker/Dockerfile (candidate image)
#   PROVIDER_JAR       build the image with this provider jar (dev: mount it) instead of the released one
#   THEME_JAR          build the image with this theme jar (dev: mount it) instead of the released one
#   SCOUTID_HELM_DIR   checkout of scoutid-keycloak-helm   (default: ../scoutid-keycloak-helm)
#   KEYCLOAK_PORT      host port of Keycloak               (default: 8280)
#   SCOUTNET_PORT      host port of the mock Scoutnet      (default: 8291)
#   KEEP=1             leave the environment running after a full run
#   KEYCLOAK_TAG, SCOUTNET_PROVIDER_VERSION, SCOUTID_THEME_VERSION   passed to the image build
set -euo pipefail

E2E="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$E2E")"

cmd=full
case "${1:-}" in up|test|down) cmd=$1; shift ;; esac
if [ "${1:-}" = dev ]; then
  case "${2:-}" in up|reload) cmd=dev-$2; shift 2 ;; *) echo "usage: run.sh dev up|reload" >&2; exit 2 ;; esac
fi

export KEYCLOAK_PORT="${KEYCLOAK_PORT:-8280}" SCOUTNET_PORT="${SCOUTNET_PORT:-8291}"
project="${COMPOSE_PROJECT_NAME:-scoutid-e2e}"
DEV_STATE="$E2E/.dev-$project"   # exists while a dev stack does: chart checkout, applied config, image
compose_files=(-f "$E2E/compose.yaml")
if [ "$cmd" = dev-up ] || [ "$cmd" = dev-reload ]; then compose_files+=(-f "$E2E/compose.dev.yaml"); fi
dc() { docker compose "${compose_files[@]}" "$@"; }
run_tests() {
  # Bare names (module, class or test) become -k patterns; options go through as they are.
  if [ "$#" -gt 0 ] && [ "${1#-}" = "$1" ]; then
    local name args=()
    for name; do args+=(-k "$name"); done
    set -- "${args[@]}"
  fi
  python3 -I -m unittest discover -s "$E2E/tests" -t "$E2E" -v "$@"
}
# The chart checkout of a running dev stack is the default for the commands that use it.
if [ -f "$DEV_STATE" ] && [ "$cmd" != dev-up ]; then
  SCOUTID_HELM_DIR="${SCOUTID_HELM_DIR:-$(sed -n 1p "$DEV_STATE")}"
fi
config_hash() {
  find "$SCOUTID_HELM_DIR/charts/scoutid-keycloak/scoutid-config" "$E2E/overlay" -type f -print0 |
    sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1
}
save_dev_state() { printf '%s\n%s\n%s\n' "$SCOUTID_HELM_DIR" "$1" "$SCOUTID_IMAGE" > "$DEV_STATE"; }
# The import cache is off so that a re-run applies every file, not only the changed ones.
reapply_config() {
  dc run --rm --no-deps -T -e IMPORT_CACHE_ENABLED=false config-chart
  dc run --rm --no-deps -T -e IMPORT_CACHE_ENABLED=false config-overlay
}

if [ "$cmd" = down ]; then
  SCOUTID_IMAGE=unused SCOUTID_HELM_DIR=. dc down -v --remove-orphans
  rm -f "$DEV_STATE"
  exit
fi

if [ "$cmd" = test ]; then
  curl -sf "http://localhost:$KEYCLOAK_PORT/realms/scoutid" >/dev/null ||
    { echo "no running stack on :$KEYCLOAK_PORT; run e2e/run.sh up first" >&2; exit 2; }
  run_tests "$@"
  exit
fi

export SCOUTID_HELM_DIR="$(cd "${SCOUTID_HELM_DIR:-$ROOT/../scoutid-keycloak-helm}" 2>/dev/null && pwd)" || {
  echo "scoutid-keycloak-helm checkout not found; set SCOUTID_HELM_DIR" >&2; exit 2; }
[ -d "$SCOUTID_HELM_DIR/charts/scoutid-keycloak/scoutid-config" ] || {
  echo "no charts/scoutid-keycloak/scoutid-config in $SCOUTID_HELM_DIR" >&2; exit 2; }

# Dev mode: the jars are mounted into the running container, not built into the image.
if [ "$cmd" = dev-up ]; then
  for v in PROVIDER_JAR THEME_JAR; do
    [ -z "${!v:-}" ] && continue
    [ -f "${!v}" ] || { echo "$v: no such file: ${!v}" >&2; exit 2; }
    export "DEV_$v=$(realpath "${!v}")"
  done
  PROVIDER_JAR='' THEME_JAR=''
fi

if [ "$cmd" = dev-reload ]; then
  [ -f "$DEV_STATE" ] || { echo "no dev stack; run e2e/run.sh dev up first" >&2; exit 2; }
  SCOUTID_IMAGE="$(sed -n 3p "$DEV_STATE")"
  export SCOUTID_IMAGE
  start=$SECONDS
  dc restart keycloak
  dc up -d --wait --no-deps --no-recreate keycloak
  hash=$(config_hash)
  if [ "$hash" != "$(sed -n 2p "$DEV_STATE")" ]; then
    echo ">> realm config changed, applying it"
    reapply_config
    save_dev_state "$hash"
  fi
  echo ">> reloaded in $((SECONDS - start)) s"
  exit 0
fi

CAND="$ROOT/docker/candidate"   # candidate jars go here (git-ignored) for the image build
clean_candidates() { find "$CAND" -maxdepth 1 -name '*.jar' -delete; }

if [ -z "${SCOUTID_IMAGE:-}" ]; then
  # One tag per compose project, so that parallel stacks do not overwrite each other's image.
  export SCOUTID_IMAGE="scoutid-keycloak:e2e${COMPOSE_PROJECT_NAME:+-$COMPOSE_PROJECT_NAME}"
  [ "$cmd" != dev-up ] || SCOUTID_IMAGE+=-dev
  args=()
  for v in KEYCLOAK_TAG SCOUTNET_PROVIDER_VERSION SCOUTID_THEME_VERSION; do
    [ -z "${!v:-}" ] || args+=(--build-arg "$v=${!v}")
  done
  clean_candidates
  trap clean_candidates EXIT
  [ -z "${PROVIDER_JAR:-}" ] || cp "$PROVIDER_JAR" "$CAND/provider.jar"
  [ -z "${THEME_JAR:-}" ] || cp "$THEME_JAR" "$CAND/theme.jar"
  echo ">> building $SCOUTID_IMAGE${PROVIDER_JAR:+ (provider: $PROVIDER_JAR)}${THEME_JAR:+ (theme: $THEME_JAR)}"
  docker build "${args[@]}" -t "$SCOUTID_IMAGE" "$ROOT/docker"
  clean_candidates
else
  [ -z "${PROVIDER_JAR:-}${THEME_JAR:-}" ] || { echo "PROVIDER_JAR/THEME_JAR cannot be combined with SCOUTID_IMAGE" >&2; exit 2; }
  docker image inspect "$SCOUTID_IMAGE" >/dev/null 2>&1 || docker pull "$SCOUTID_IMAGE"
fi

status=1
cleanup() {
  clean_candidates
  if [ "$status" -ne 0 ]; then
    mkdir -p "$E2E/logs"
    dc logs --no-color > "$E2E/logs/compose.log" 2>&1 || true
    echo ">> FAILED; logs in e2e/logs/compose.log" >&2
  fi
  # `up`, `dev up` and KEEP=1 leave the stack running, unless startup itself failed.
  if [ "$status" -ne 0 ] || { [ "$cmd" != up ] && [ "$cmd" != dev-up ] && [ "${KEEP:-}" != 1 ]; }; then
    dc down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

dc down -v --remove-orphans >/dev/null 2>&1 || true
rm -f "$DEV_STATE"
echo ">> starting Keycloak, Postgres, mock Scoutnet"
dc up -d --build --wait postgres mock-scoutnet keycloak
echo ">> applying realm config (chart, then test overlay)"
dc run --rm --no-deps -T config-chart
dc run --rm --no-deps -T config-overlay
if [ "$cmd" = dev-up ]; then
  save_dev_state "$(config_hash)"
  status=0
  echo ">> dev stack up; after a change: e2e/run.sh dev reload   stop with: e2e/run.sh down"
  exit 0
fi
if [ "$cmd" = up ]; then
  status=0
  echo ">> up; run the tests with: e2e/run.sh test   stop with: e2e/run.sh down"
  exit 0
fi
echo ">> running tests"
run_tests "$@" && status=0 || status=$?
exit "$status"
