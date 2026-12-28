#!/usr/bin/env bash
# The T3 policy for one Dependabot pull request: an image patch update is marked for
# held-updates.sh, which merges it after the hold; a minor or major image update gets the overview
# comment; anything else is left alone.
#
#   dependabot-update.sh PR HEAD_SHA   with UPDATES set to dependabot/fetch-metadata's
#                                      updated-dependencies-json
#
# The caller has checked that only Dependabot changed the pull request. Needs GH_TOKEN and
# GITHUB_REPOSITORY.
set -euo pipefail

pr=${1:?usage: dependabot-update.sh PR HEAD_SHA}
sha=${2:?}
scripts=$(dirname "$0")

if ! jq -e 'length > 0 and all(.[]; .packageEcosystem | startswith("docker"))' <<<"${UPDATES:?}" >/dev/null; then
  echo "Not an image update; normal review."
  exit 0
fi
if jq -e 'all(.[]; .updateType == "version-update:semver-patch")' <<<"$UPDATES" >/dev/null; then
  until=$("$scripts/hold-until.sh" "$pr")
  # Auto-merge may be on for an earlier version of this PR.
  [ "$(date +%s)" -ge "$until" ] || gh pr merge "$pr" --disable-auto 2>/dev/null || true
  marker='<!-- scoutid-patch-hold'
  "$scripts/comment.sh" "$pr" "$marker" <<BODY
$marker $sha -->
Patch update: approved and set to auto-merge by the first daily run after $(date -u -d "@$until" '+%F %R') UTC, merging once the required checks pass.

For an urgent fix, merge it by hand now. To stop it, close the pull request.
BODY
else
  # An earlier patch version of this PR may have had auto-merge enabled.
  gh pr merge "$pr" --disable-auto 2>/dev/null || true
  jq -r '.[] | [.dependencyName, .prevVersion, .newVersion, ""] | join("|")' <<<"$UPDATES" |
    "$scripts/overview.sh" "$pr"
fi
