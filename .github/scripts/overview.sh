#!/usr/bin/env bash
# Post (or update) the one upgrade-overview comment on a pull request for a minor or major update
# (decision T3): what changes, where the upstream notes are, what to read before approving.
#
#   overview.sh PR_NUMBER   with lines  name|from|to|release-notes-url  on stdin (url may be empty)
#
# Needs GH_TOKEN and GITHUB_REPOSITORY (set by Actions). DRY_RUN=1 prints the comment instead.
set -euo pipefail

pr=${1:?usage: overview.sh PR_NUMBER < items}
marker='<!-- scoutid-upgrade-overview -->'
server=${GITHUB_SERVER_URL:-https://github.com}
repo=${GITHUB_REPOSITORY:-Scouterna/scoutid-keycloak}

changes="" keycloak_version="" kc='quay.io/keycloak/keycloak'
while IFS='|' read -r name from to url; do
  [ -n "$name" ] || continue
  [ "$name" != "$kc" ] || keycloak_version=$to
  changes+="| \`$name\` | $from | $to | ${url:+[release notes]($url)} |"$'\n'
done

body="$marker
## Upgrade overview

This is a minor or major update, so it is not merged automatically. Approve it when the points below are done.

| Component | From | To | Upstream |
|---|---|---|---|
$changes
**Before approving**
"
if [ -n "$keycloak_version" ]; then
  body+="- [ ] Read the [Keycloak release notes](https://www.keycloak.org/docs/latest/release_notes/) and the [GitHub release](https://github.com/keycloak/keycloak/releases/tag/$keycloak_version).
- [ ] Read the [upgrading guide](https://www.keycloak.org/docs/latest/upgrading/) for every item that applies to us: custom providers (our authenticator, the theme), the database, the realm config, features we enable (\`KC_FEATURES\`).
- [ ] Check that the keycloak-config-cli image tag in \`e2e/compose.yaml\` and the Keycloak version in the provider's \`pom.xml\` and the chart's \`appVersion\` follow the new version.
"
fi
body+="- [ ] The [checks of this PR]($server/$repo/pull/$pr/checks) are green: the image builds and the e2e suite passes.
- [ ] Nothing in the e2e suite covers the change you were worried about? Add a test before merging.
"

if [ "${DRY_RUN:-}" = 1 ]; then printf '%s\n' "$body"; exit; fi

"$(dirname "$0")/comment.sh" "$pr" "$marker" <<<"$body"
