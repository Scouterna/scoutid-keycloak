#!/bin/bash
# Dev mode only (compose.dev.yaml): put the mounted jars in place of the released ones, then start
# Keycloak as usual. Timestamps are kept, so Keycloak re-augments only for a jar that changed.
set -euo pipefail
cd /opt/keycloak/providers
if [ -s /opt/scoutid-dev/provider.jar ]; then
  rm -f keycloak-scoutnet-authenticator*.jar
  cp --preserve=timestamps /opt/scoutid-dev/provider.jar keycloak-scoutnet-authenticator.jar
fi
if [ -s /opt/scoutid-dev/theme.jar ]; then
  cp --preserve=timestamps /opt/scoutid-dev/theme.jar keycloak-theme-for-kc-all-other-versions.jar
fi
exec /opt/keycloak/custom_entrypoint.sh "$@"
