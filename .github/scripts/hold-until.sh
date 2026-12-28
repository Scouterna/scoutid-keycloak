#!/usr/bin/env bash
# Print when a patch update may be merged automatically (seconds since the epoch): HOLD_DAYS after
# SINCE, so that a broken or malicious release has time to be noticed. A person can merge earlier.
#
#   hold-until.sh PR [SINCE]
#
# SINCE is when the version was released. Without it: when the pull request was opened, or last
# retitled (a new version in the same pull request). Pushes, such as rebases, do not move it.
# Needs GH_TOKEN and GITHUB_REPOSITORY.
set -euo pipefail

HOLD_DAYS=${HOLD_DAYS:-3}   # the one place to change the hold

pr=${1:?usage: hold-until.sh PR [SINCE]}
since=${2:-}
if [ -z "$since" ]; then
  repo=${GITHUB_REPOSITORY:?}
  created=$(gh api "repos/$repo/pulls/$pr" --jq .created_at)
  renamed=$(gh api "repos/$repo/issues/$pr/timeline" --paginate --jq '.[] | select(.event == "renamed") | .created_at')
  since=$(printf '%s\n' "${created:?}" "$renamed" | sort | tail -n1)
fi
start=$(date -u -d "$since" +%s)
echo $((start + HOLD_DAYS * 86400))
