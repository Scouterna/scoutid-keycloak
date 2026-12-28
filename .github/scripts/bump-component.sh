#!/usr/bin/env bash
# Bump one of our own components in docker/Dockerfile to its latest GitHub release and open or
# update the pull request: one branch, one PR per component. A patch bump is approved and set to
# auto-merge (which waits for the required checks) once the release is past the hold; a minor or major bump gets the upgrade overview comment instead (T3).
#
#   bump-component.sh ARG_NAME SOURCE_REPO PR_NAME ASSET
#   bump-component.sh SCOUTNET_PROVIDER_VERSION Scouterna/scoutid-keycloak-provider provider \
#     'keycloak-scoutnet-authenticator-@VERSION@.jar'
#
# ASSET is the release asset the Dockerfile downloads (@VERSION@ is the version). Its SHA-256 is
# computed from the asset of the new release and written to the ARG that replaces _VERSION with
# _SHA256 (SCOUTNET_PROVIDER_VERSION -> SCOUTNET_PROVIDER_SHA256); the Dockerfile verifies it.
#
# Run from the repository root with a token that may push and open PRs (the GitHub App token, not
# GITHUB_TOKEN: pull requests created with GITHUB_TOKEN do not start workflows, so no e2e would run).
# Needs GH_TOKEN, BASE (the branch to bump; default main), GITHUB_REPOSITORY and APPROVE_TOKEN (the
# workflow's GITHUB_TOKEN, to approve a patch bump; see enable-auto-merge.sh).
set -euo pipefail

arg=${1:?usage: bump-component.sh ARG_NAME SOURCE_REPO PR_NAME ASSET}
src=${2:?}
name=${3:?}
asset_template=${4:?}
sha_arg=${arg%_VERSION}_SHA256
base=${BASE:-main}
# The checks that must be required on the base branch before a PR may be merged automatically.
REQUIRED_CHECKS=(build "e2e / e2e")
dockerfile=docker/Dockerfile
branch=bump/$name
scripts=$(dirname "$0")

current=$(sed -n "s/^ARG $arg=\"\(.*\)\"\$/\1/p" "$dockerfile")
[ -n "$current" ] || { echo "ARG $arg not found in $dockerfile" >&2; exit 1; }
grep -q "^ARG $sha_arg=" "$dockerfile" || { echo "ARG $sha_arg not found in $dockerfile" >&2; exit 1; }

# `gh release view` without a tag is the latest release that is neither a draft nor a pre-release.
read -r tag url released < <(gh release view --repo "$src" --json tagName,url,publishedAt --jq '[.tagName, .url, .publishedAt] | @tsv')
latest=${tag#v}
level=$("$scripts/semver-level.sh" "$current" "$latest")
case $level in
  none) echo "$name is at its latest release ($current)"; exit 0 ;;
  downgrade) echo "$name: $dockerfile has $current, newer than the latest release $latest; leaving it" >&2; exit 0 ;;
esac
echo "$name: $current -> $latest ($level)"

# The checksum comes from the asset of the release itself, downloaded here.
asset=${asset_template//@VERSION@/$latest}
download=$(mktemp -d)
trap 'rm -rf "$download"' EXIT
gh release download "$tag" --repo "$src" --pattern "$asset" --dir "$download"
[ -f "$download/$asset" ] || { echo "release $tag of $src has no asset $asset" >&2; exit 1; }
sha=$(sha256sum "$download/$asset" | cut -d' ' -f1)

git config user.name "scoutid-bot"
git config user.email "scoutid-bot@users.noreply.github.com"
git switch -C "$branch"
sed -i -e "s/^ARG $arg=\".*\"\$/ARG $arg=\"$latest\"/" -e "s/^ARG $sha_arg=\".*\"\$/ARG $sha_arg=\"$sha\"/" "$dockerfile"
git commit -q -am "build(deps): bump the $name to $latest"
pr=$(gh pr list --head "$branch" --base "$base" --state open --json number --jq '.[0].number // empty')

# Pushing an identical tree again would only restart the checks.
if git fetch -q origin "+refs/heads/$branch:refs/remotes/origin/$branch" 2>/dev/null && [ "$(git rev-parse "origin/$branch^{tree}")" = "$(git rev-parse 'HEAD^{tree}')" ]; then
  echo "$branch is up to date"
else
  # Auto-merge enabled for the previous version must not merge this one.
  [ -z "$pr" ] || gh pr merge "$pr" --disable-auto 2>/dev/null || true
  git push --force origin "$branch"
fi

label=component-bump
gh label create "$label" --force --color 0e8a16 --description "Bump of a ScoutID component, opened by bump-components.yml" >/dev/null
title="build(deps): bump the $name to $latest"
notes="Bumps \`$arg\` from $current to $latest ($level), and \`$sha_arg\` to the SHA-256 of \`$asset\` ($sha). The image build verifies the download against it.

Release notes: $url

Opened by \`.github/workflows/bump-components.yml\`. A patch bump is approved and merges itself once the release is a few days old and the required checks pass; merge it by hand if it is urgent. A minor or major bump waits for a person to approve it."

if [ -n "$pr" ]; then
  gh pr edit "$pr" --title "$title" --body "$notes" >/dev/null
else
  pr=$(gh pr create --head "$branch" --base "$base" --title "$title" --body "$notes" --label "$label" | grep -o '[0-9]*$')
fi

if [ "$level" = patch ]; then
  RELEASED_AT=$released "$scripts/enable-auto-merge.sh" "$pr" "$base" "${REQUIRED_CHECKS[@]}"
else
  # An earlier patch bump of the same branch may have had auto-merge enabled.
  gh pr merge "$pr" --disable-auto 2>/dev/null || true
  echo "$name|$current|$latest|$url" | "$scripts/overview.sh" "$pr"
fi
