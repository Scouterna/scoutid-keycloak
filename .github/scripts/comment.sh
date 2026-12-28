#!/usr/bin/env bash
# Post the comment on stdin, or update the one the workflows posted before that starts with MARKER.
#
#   comment.sh PR MARKER < body
#
# Needs GH_TOKEN and GITHUB_REPOSITORY.
set -euo pipefail

pr=${1:?usage: comment.sh PR MARKER < body}
marker=${2:?}
repo=${GITHUB_REPOSITORY:?}
body=$(cat)

id=$(gh api "repos/$repo/issues/$pr/comments" --paginate \
  --jq ".[] | select(.user.login == \"github-actions[bot]\" and (.body | startswith(\"$marker\"))) | .id")
id=${id%%$'\n'*}
if [ -n "$id" ]; then
  gh api -X PATCH "repos/$repo/issues/comments/$id" -f body="$body" >/dev/null
else
  gh api "repos/$repo/issues/$pr/comments" -f body="$body" >/dev/null
fi
