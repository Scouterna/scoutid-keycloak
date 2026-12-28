#!/usr/bin/env bash
# Tests for the scripts in this directory. Run: .github/scripts/test-scripts.sh
set -uo pipefail
cd "$(dirname "$0")" || exit 2
fail=0
check() { # description expected actual
  if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fail=1; fi
}

lvl() { ./semver-level.sh "$@" 2>/dev/null || echo "error"; }
check "patch"                 patch     "$(lvl 1.0.2 1.0.3)"
check "minor resets patch"    minor     "$(lvl 1.0.9 1.1.0)"
check "major"                 major     "$(lvl 1.9.9 2.0.0)"
check "major beats minor"     major     "$(lvl 1.2.3 2.1.0)"
check "same"                  none      "$(lvl 26.8.4 26.8.4)"
check "leading v"             patch     "$(lvl v1.0.0 v1.0.1)"
check "numeric, not lexical"  patch     "$(lvl 1.0.9 1.0.10)"
check "downgrade"             downgrade "$(lvl 1.2.0 1.1.9)"
check "pre-release rejected"  error     "$(lvl 1.0.0 1.1.0-rc1)"
check "missing argument"      error     "$(lvl 1.0.0)"

# overview.sh renders the comment without posting when DRY_RUN is set.
out=$(DRY_RUN=1 ./overview.sh 12 <<'IN'
quay.io/keycloak/keycloak|26.8.4|26.9.0|
provider|1.0.2|1.1.0|https://example.test/provider/releases/tag/v1.1.0
IN
)
check "overview has marker"        1 "$(grep -c '<!-- scoutid-upgrade-overview -->' <<<"$out")"
check "overview links keycloak"    1 "$(grep -c 'github.com/keycloak/keycloak/releases/tag/26.9.0' <<<"$out")"
check "overview links the release" 1 "$(grep -c 'https://example.test/provider/releases/tag/v1.1.0' <<<"$out")"
check "overview has checklist"     1 "$(grep -c 'release_notes' <<<"$out")"
out=$(DRY_RUN=1 ./overview.sh 12 <<<"provider|1.0.2|1.1.0|u")
check "no keycloak items, no keycloak links" 0 "$(grep -c 'keycloak.org' <<<"$out")"

# bump-component.sh against a local "remote" and a stub gh that logs its calls.
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/bin"
cat > "$work/bin/gh" <<'STUB'
#!/usr/bin/env bash
echo "gh $*" >> "$GH_LOG"
case "$1 $2" in
  "release view") printf '%s\t%s\t%s\n' "$RELEASE_TAG" "https://example.test/releases/tag/$RELEASE_TAG" "${RELEASED:-2000-01-01T00:00:00Z}" ;;
  "pr list") printf '%s' "${PRS-}" ;;
  "pr merge") echo "merge with token $GH_TOKEN" >> "$GH_LOG" ;;
  "api repos/o/r/pulls/9") echo "${CREATED:-2000-01-01T00:00:00Z}" ;;
  "api repos/o/r/issues/9/timeline") printf '%s' "${RENAMED-}" ;;
  "api repos/o/r/issues/9/comments")
    # The id of the comment, if it starts with the marker the --jq filter asks for.
    if [[ $* == *--jq* && -n ${COMMENT-} && $COMMENT == "$(sed -n 's/.*startswith("\([^"]*\)").*/\1/p' <<<"$*")"* ]]; then echo 55; fi ;;
  "pr create") echo "https://example.test/pull/7" ;;
  "release download") # the asset is the same for every run of one tag
    while [ $# -gt 0 ]; do case $1 in --pattern) pattern=$2 ;; --dir) dir=$2 ;; esac; shift; done
    printf 'jar of %s' "$RELEASE_TAG" > "$dir/$pattern" ;;
  "api repos/o/r/branches/main") printf '%s' "${PROTECTION-build
e2e / e2e}" ;;
  "api repos/o/r/rules/branches/main") printf '%s' "${RULES-}" ;;
  "pr review")
    echo "approval with token $GH_TOKEN" >> "$GH_LOG"
    if [ -n "${REFUSE-}" ]; then echo "GitHub Actions is not permitted to approve pull requests." >&2; exit 1; fi ;;
esac
STUB
chmod +x "$work/bin/gh"
bump() { # release tag -> runs the script in a fresh clone of main; prints nothing, fills $work/log
  rm -rf "$work/clone" "$work/log"
  git clone -q "$work/remote.git" "$work/clone" 2>/dev/null
  (cd "$work/clone" && PATH="$work/bin:$PATH" GH_LOG="$work/log" RELEASE_TAG=$1 \
    GH_TOKEN=app APPROVE_TOKEN=actions \
    GITHUB_REPOSITORY=o/r .github/scripts/bump-component.sh SCOUTNET_PROVIDER_VERSION o/provider provider \
    'provider-@VERSION@.jar' >"$work/out" 2>&1)
}
git init -q --bare -b main "$work/remote.git"
git init -q -b main "$work/seed"
mkdir -p "$work/seed/docker" "$work/seed/.github"
printf 'ARG SCOUTNET_PROVIDER_VERSION="1.0.2"\nARG SCOUTNET_PROVIDER_SHA256="old"\nARG OTHER="1.0.2"\n' > "$work/seed/docker/Dockerfile"
cp -R . "$work/seed/.github/scripts"
git -C "$work/seed" add -A
git -C "$work/seed" -c user.name=t -c user.email=t@example.test commit -q -m init
git -C "$work/seed" push -q "$work/remote.git" main

bump v1.0.3
check "patch: branch has the new ARG" 'ARG SCOUTNET_PROVIDER_VERSION="1.0.3"' \
  "$(git -C "$work/remote.git" show bump/provider:docker/Dockerfile | head -1)"
check "patch: other ARG untouched" 'ARG OTHER="1.0.2"' "$(git -C "$work/remote.git" show bump/provider:docker/Dockerfile | tail -1)"
check "patch: checksum of the release asset" "ARG SCOUTNET_PROVIDER_SHA256=\"$(printf 'jar of v1.0.3' | sha256sum | cut -d' ' -f1)\"" \
  "$(git -C "$work/remote.git" show bump/provider:docker/Dockerfile | sed -n 2p)"
check "patch: asset downloaded by name" 1 "$(grep -c '^gh release download v1.0.3 --repo o/provider --pattern provider-1.0.3.jar' "$work/log")"
check "patch: auto-merge enabled" 1 "$(grep -c '^gh pr merge 7 --auto --squash' "$work/log")"
check "patch: no overview" 0 "$(grep -c 'issues/7/comments' "$work/log")"
check "patch: approved" 1 "$(grep -c '^gh pr review 7 --approve --body .*patch update.*required status checks' "$work/log")"
check "patch: approved with the workflow token, not the App's" 1 "$(grep -c '^approval with token actions$' "$work/log")"
check "patch: auto-merge with the App token" 1 "$(grep -c '^merge with token app$' "$work/log")"

before=$(git -C "$work/remote.git" rev-parse bump/provider)
sleep 1   # a new commit would get a new timestamp and so a new hash
bump v1.0.3
check "unchanged branch is not pushed again" "$before" "$(git -C "$work/remote.git" rev-parse bump/provider)"

bump v1.1.0
check "minor: auto-merge disabled" 1 "$(grep -c '^gh pr merge 7 --disable-auto' "$work/log")"
check "minor: overview posted" 1 "$(grep -c 'gh api .*issues/7/comments.* -f body=' "$work/log")"
check "minor: no auto-merge" 0 "$(grep -c -- '--auto --squash' "$work/log")"
check "minor: not approved" 0 "$(grep -c 'pr review' "$work/log")"
bump v2.0.0
check "major: not approved" 0 "$(grep -c 'pr review' "$work/log")"

PROTECTION='' bump v1.0.4
check "patch without required checks: no auto-merge" 0 "$(grep -c 'pr merge' "$work/log")"
check "patch without required checks: not approved" 0 "$(grep -c 'pr review' "$work/log")"
check "patch without required checks: warning" 1 "$(grep -c '^::warning::.*no required status checks' "$work/out")"
PROTECTION=build bump v1.0.5
check "patch without the e2e check required: no auto-merge" 0 "$(grep -c 'pr merge' "$work/log")"
check "patch without the e2e check required: not approved" 0 "$(grep -c 'pr review' "$work/log")"
check "patch without the e2e check required: warning" 1 "$(grep -c "^::warning::.*'e2e / e2e'" "$work/out")"
PROTECTION='' RULES=$'build\ne2e / e2e' bump v1.0.6
check "checks required by a ruleset count" 1 "$(grep -c '^gh pr merge 7 --auto --squash' "$work/log")"

REFUSE=1 bump v1.0.7
check "approval refused: the run succeeds" 0 "$?"
check "approval refused: auto-merge stays on for a human approval" 1 "$(grep -c '^gh pr merge 7 --auto --squash' "$work/log")"
check "approval refused: warning names the setting" 1 "$(grep -c '^::warning::Could not approve PR #7.*create and approve pull requests' "$work/out")"

RELEASED=$(date -u +%FT%TZ) bump v1.0.8
check "young release: PR opened" 1 "$(grep -c '^gh pr create' "$work/log")"
check "young release: no auto-merge, no approval" 0 "$(grep -c -- '--auto --squash\|pr review' "$work/log")"
PRS=7 bump v1.0.9
check "new version in an open PR: auto-merge off before the push" 1 "$(grep -c '^gh pr merge 7 --disable-auto' "$work/log")"

bump v1.0.2
check "latest release equals current: nothing happens" 0 "$(grep -c '^gh pr' "$work/log")"

# hold-until.sh, dependabot-update.sh and held-updates.sh with the same stub.
run() { # script args... -> fills $work/log and $work/out
  : > "$work/log"
  PATH="$work/bin:$PATH" GH_LOG="$work/log" GH_TOKEN=actions GITHUB_REPOSITORY=o/r "$@" >"$work/out" 2>&1
}
now=$(date -u +%FT%TZ)
old=2000-01-01T00:00:00Z
day=$((24 * 3600))
start=$(date -u -d "$old" +%s)
run ./hold-until.sh 9
check "hold: 3 days after the PR was opened" $((start + 3 * day)) "$(cat "$work/out")"
RENAMED=2000-01-05T00:00:00Z run ./hold-until.sh 9
check "hold: restarts when the PR is retitled" $((start + 7 * day)) "$(cat "$work/out")"
run ./hold-until.sh 9 2000-01-02T00:00:00Z
check "hold: the release time when given" $((start + 4 * day)) "$(cat "$work/out")"
HOLD_DAYS=10 run ./hold-until.sh 9
check "hold: the length is a setting" $((start + 10 * day)) "$(cat "$work/out")"

dependabot() { # ecosystem update-type... (one dependency per type)
  local eco=$1; shift
  UPDATES=$(for type; do
    printf '{"dependencyName":"img","packageEcosystem":"%s","updateType":"version-update:semver-%s","prevVersion":"1","newVersion":"2"}\n' "$eco" "$type"
  done | jq -s .) run ./dependabot-update.sh 9 abc123
}
dependabot docker patch patch
check "dependabot patch: marked with the head commit" 1 "$(grep -c 'issues/9/comments -f body=<!-- scoutid-patch-hold abc123 -->' "$work/log")"
check "dependabot patch: no auto-merge, no approval" 0 "$(grep -c 'pr review\|pr merge' "$work/log")"
CREATED=$now dependabot docker patch
check "young dependabot patch: earlier auto-merge switched off" 1 "$(grep -c '^gh pr merge 9 --disable-auto' "$work/log")"
COMMENT='<!-- scoutid-patch-hold old -->' dependabot docker patch
check "dependabot patch again: the mark is updated" 1 "$(grep -c '^gh api -X PATCH repos/o/r/issues/comments/55 ' "$work/log")"
for types in minor major "patch minor"; do
  # shellcheck disable=SC2086 # one argument per type
  dependabot docker $types
  check "dependabot $types: overview, not marked, never auto-merged" "1 0" \
    "$(grep -c 'gh api repos/o/r/issues/9/comments -f body=<!-- scoutid-upgrade-overview' "$work/log") $(grep -c 'patch-hold\|pr review\|--auto --squash' "$work/log")"
done
dependabot github_actions patch
check "dependabot action patch: left for review" 0 "$(grep -c '^gh' "$work/log")"

held() {
  PRS=${PRS-9 abc123} MERGE_TOKEN=${MERGE_TOKEN-app} COMMENT=${COMMENT-'<!-- scoutid-patch-hold abc123 -->'} \
    run ./held-updates.sh main
}
held
check "held, old enough: auto-merge of the marked commit" 1 "$(grep -c '^gh pr merge 9 --auto --squash --match-head-commit abc123' "$work/log")"
check "held, old enough: merge with the App token" 1 "$(grep -c '^merge with token app$' "$work/log")"
check "held, old enough: approved with the workflow token" 1 "$(grep -c '^approval with token actions$' "$work/log")"
CREATED=$now held
check "held, too young: no auto-merge, no approval" 0 "$(grep -c -- '--auto --squash\|pr review' "$work/log")"
RENAMED=$now held
check "held, retitled lately: no auto-merge" 0 "$(grep -c -- '--auto --squash' "$work/log")"
COMMENT='' held
check "not marked (minor, major): left alone" 0 "$(grep -c 'pr merge\|pr review' "$work/log")"
COMMENT='<!-- scoutid-patch-hold off -->' held
check "changed by a person: left alone" 0 "$(grep -c 'pr merge\|pr review' "$work/log")"
PRS='9 def456' held
check "head moved since it was marked: left alone" 0 "$(grep -c 'pr merge\|pr review' "$work/log")"
PROTECTION='' held
check "held without required checks: no auto-merge" 0 "$(grep -c 'pr merge\|pr review' "$work/log")"
MERGE_TOKEN='' held
check "no App token: nothing merged or approved" 0 "$(grep -c '^gh' "$work/log")"
check "no App token: warning" 1 "$(grep -c '^::warning::auto-merge not enabled: SCOUTID_BOT_\* secrets missing' "$work/out")"
REFUSE=1 held
check "held, approval refused: the run succeeds" 0 "$?"
check "held, approval refused: warning" 1 "$(grep -c '^::warning::Could not approve PR #9' "$work/out")"

exit $fail
