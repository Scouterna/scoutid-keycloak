#!/usr/bin/env bash
# Approve and auto-merge the open Dependabot image patches whose hold has passed.
#
#   held-updates.sh BASE
#
# A pull request qualifies only if dependabot-update.sh marked its current head commit as a patch
# update changed by nobody but Dependabot. The merge needs MERGE_TOKEN, the GitHub App token: a
# merge enabled with GITHUB_TOKEN starts no push workflows, so no image would be built.
# Needs GH_TOKEN (GITHUB_TOKEN, which approves) and GITHUB_REPOSITORY.
set -euo pipefail

base=${1:?usage: held-updates.sh BASE}
repo=${GITHUB_REPOSITORY:?}
scripts=$(dirname "$0")

if [ -z "${MERGE_TOKEN:-}" ]; then
  echo "::warning::auto-merge not enabled: SCOUTID_BOT_* secrets missing; a GITHUB_TOKEN merge would not build the image"
  exit 0
fi

# Drafts are left alone, and so is what is already approved and set to auto-merge.
prs=$(gh pr list --repo "$repo" --base "$base" --author app/dependabot --state open --limit 100 \
  --json number,headRefOid,isDraft,autoMergeRequest,reviewDecision \
  --jq '.[] | select((.isDraft | not) and (.autoMergeRequest == null or .reviewDecision != "APPROVED")) | "\(.number) \(.headRefOid)"')

status=0
while read -r pr sha; do
  [ -n "$pr" ] || continue
  marked=$(gh api "repos/$repo/issues/$pr/comments" --paginate \
    --jq ".[] | select(.user.login == \"github-actions[bot]\" and (.body | startswith(\"<!-- scoutid-patch-hold $sha -->\"))) | .id")
  [ -n "$marked" ] || continue
  # One failing pull request must not stop the others.
  HEAD_SHA=$sha "$scripts/enable-auto-merge.sh" "$pr" "$base" build "e2e / e2e" </dev/null ||
    { echo "::error::Could not enable auto-merge for PR #$pr."; status=1; }
done <<<"$prs"
exit $status
