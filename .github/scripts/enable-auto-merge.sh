#!/usr/bin/env bash
# Enable auto-merge on a patch update and approve it, but only when the hold has passed (see
# hold-until.sh) and the base branch has required status checks: without them `gh pr merge --auto`
# has nothing to wait for and merges at once. Otherwise the PR is left for a human, or a later run.
# Call it for patch updates only.
#
#   enable-auto-merge.sh PR BASE [EXPECTED_CHECK...]
#
# Needs GH_TOKEN and GITHUB_REPOSITORY. The checks are read from the branch protection and from
# active rulesets (both readable with a read-only token). Every EXPECTED_CHECK must be among them.
# MERGE_METHOD (default --squash) is passed to gh.
# RELEASED_AT (optional) starts the hold; see hold-until.sh. HEAD_SHA (optional) is the only head
# commit to enable auto-merge for.
# MERGE_TOKEN (default GH_TOKEN) enables auto-merge. It must be the GitHub App token: a merge
# enabled with GITHUB_TOKEN starts no push workflows.
# APPROVE_TOKEN (default GH_TOKEN) submits the approval: it must not belong to the PR's author. If
# GitHub refuses the approval, a ::warning:: is printed and a required approval is left to a human.
set -euo pipefail

pr=${1:?usage: enable-auto-merge.sh PR BASE [EXPECTED_CHECK...]}
base=${2:?}
shift 2
repo=${GITHUB_REPOSITORY:?}
scripts=$(dirname "$0")

until=$("$scripts/hold-until.sh" "$pr" "${RELEASED_AT:-}")
if [ "$(date +%s)" -lt "$until" ]; then
  # Auto-merge may be on for an earlier version of this PR.
  gh pr merge "$pr" --disable-auto 2>/dev/null || true
  echo "::notice::PR #$pr is held until $(date -u -d "@$until" '+%F %R') UTC; not enabling auto-merge yet."
  exit 0
fi

classic=$(gh api "repos/$repo/branches/$base" --jq '[.protection.required_status_checks.checks[]?.context, .protection.required_status_checks.contexts[]?] | .[]')
rulesets=$(gh api "repos/$repo/rules/branches/$base" --jq '[.[] | select(.type == "required_status_checks") | .parameters.required_status_checks[].context] | .[]')
required=$(printf '%s\n%s\n' "$classic" "$rulesets" | sed '/^$/d' | sort -u)

if [ -z "$required" ]; then
  echo "::warning::Branch $base has no required status checks, so auto-merge would merge PR #$pr at once. Not enabling it; merge by hand after the checks pass."
  exit 0
fi
for check in "$@"; do
  if ! grep -qxF -- "$check" <<<"$required"; then
    echo "::warning::Required status checks of $base do not include '$check'. Not enabling auto-merge for PR #$pr."
    exit 0
  fi
done

GH_TOKEN=${MERGE_TOKEN:-${GH_TOKEN:-}} gh pr merge "$pr" --auto "${MERGE_METHOD:---squash}" \
  ${HEAD_SHA:+--match-head-commit "$HEAD_SHA"}

if ! GH_TOKEN=${APPROVE_TOKEN:-${GH_TOKEN:-}} gh pr review "$pr" --approve \
  --body "Automatic approval of a patch update. Merging still waits for the required status checks."; then
  echo "::warning::Could not approve PR #$pr. Check 'Allow GitHub Actions to create and approve pull requests' (Settings, Actions, General). If $base requires an approval, a person has to approve."
fi
