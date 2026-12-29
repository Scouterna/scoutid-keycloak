# Test and release plan

**Status: phases 0–4, data freshness, consent by default and multi-account
phase 1 are built on local, linearly stacked branches, not yet merged (see Merge
order).** Goal: every new Keycloak version, and every provider, theme or chart
release, is built into a candidate image, tested end to end, rehearsed on staging,
and only then promoted to production. New features, starting with multi-account
login, are built on this foundation.

## Decisions

| # | Decision |
|---|---|
| T1 | The end-to-end suite and its mocks live in this repo, under `e2e/`. Other repos' CI calls it through a reusable workflow. |
| T2 | Integration tests run against a **mock Scoutnet** by default. Its answers are recordings of the real Scoutnet, made with dedicated test accounts, and `e2e/scoutnet-check.py` compares the two on demand, without Keycloak. |
| T3 | **Patch releases** of Keycloak (and of our own components) are applied automatically when every test is green. **Minor and major** releases need a human approval. The approval PR carries an overview: what changed upstream, upgrade notes that apply to us, and the test results. |
| T4 | BankID is the e-ID that matters. The e2e suite has a fake BankID identity provider until a realistic BankID test environment is available. Freja is a possible later add-on and is not mocked for now. |
| T5 | The e2e environment uses the real ScoutID image, Postgres, `start --optimized` and the chart's realm config (`scoutid-keycloak-helm/charts/scoutid-keycloak/scoutid-config`), not a dev-mode copy. |

## Current state

- The Keycloak version is pinned by hand in `docker/Dockerfile`, next to the
  provider and theme versions. Recent bumps (26.8.2 → 26.8.4) were manual commits.
- `build-image.yml` builds and pushes `sha-*`, semver tags and `latest` on every
  push. Nothing runs the image before it is pushed.
- Provider and theme build only when a release is published; their unit tests
  run only then. The provider's integration tests need real Scoutnet credentials
  and a hand-started Keycloak, so they never run in CI.
- The Keycloak version differs between the image, the provider's compile
  dependency and the chart's `appVersion`.
- No Renovate or Dependabot.
- Releases are rehearsed by hand: the image tag is set on staging, staging is
  started and checked, then prod gets the same tag and staging is stopped again.
  Dev follows `latest`.

## Target pipeline

```
Renovate PR (Keycloak, provider, theme, keycloak-config-cli; related versions grouped)
 → build candidate image (tag cand-<sha>; never latest)
 → e2e fresh:   candidate + Postgres + mock Scoutnet + fake BankID + chart realm config
                → HTTP e2e suite + short browser smoke test
 → e2e upgrade: previous release image with data → candidate on the same database
                → users, credentials, stored Scoutnet tokens and sessions survive;
                  re-running the realm config is a no-op
 → patch: auto-merge | minor/major: approval PR with overview (T3)
 → merge: release image, latest moves (dev follows)
 → bot PR to infra: rehearse on staging, then a second PR moves prod (human merge)
```

Provider, theme and chart PRs call the same e2e workflow with their candidate
artifact (jar or chart) built into a candidate image.

## Phases

| Phase | Work | Effort |
|---|---|---|
| 0 | PR CI (build + unit tests) in provider and theme; align the Keycloak version across image, provider and chart | ½ day |
| 1 | `e2e/` in this repo: compose environment (T5), mock Scoutnet, fake BankID, test clients overlay, HTTP e2e suite for today's behaviour (password login, claims, cookie re-auth with stored token, profile sync); runs on every PR | 2–3 days |
| 2 | Dockerfile build args for candidate jars; reusable workflow for provider/theme/chart PRs; Renovate with the T3 policy and the approval overview | 1–2 days |
| 3 | Upgrade test from the previous release (`e2e/run.sh upgrade`); browser smoke test (`e2e/run.sh smoke`); both wired into `e2e.yml`. Built on `test/upgrade-and-smoke` | 2–3 days |
| 4 | Recorded Scoutnet answers for the mock, and a check of them with test accounts (`scoutnet-check.py`). Built on `test/external-scoutnet` | 1 day |
| 5 | Staging rehearsal and prod promotion PRs to infra | 1–2 days |

Then multi-account login is built in production quality on top, each step with
its tests in the suite: (1) several accounts in one browser and the two login
methods, (2) person users with BankID and self links, (3) guardian links. The
prototype on `proto/multi-account` in the provider and theme repos is the
reference; its design is `scoutid-keycloak-provider/docs/multi-account-login-plan.md`.

## Merge order

The branches are stacked linearly per repository; the rows below are the order across
repositories. Each step is green on its own once the rows it needs are merged and, where
noted, released. The e2e callers in the provider, theme and chart workflows fail until
`e2e.yml` from row 7 is on this repository's `main`.

A chart change that uses new provider ids (freshness executor, consent executor, account
chooser) needs, in this order: a provider release, the image (a commit on `main` pinning
it in `docker/Dockerfile`; the "bump PR" rows), then the chart, whose e2e builds the image
from this repository's `main`.

**Before each chart release, an image release with what the chart needs runs in prod.**
Deployments pin released image tags, and the chart's config job fails, or nobody can log
in, on an image without it. So: merge the bump PR, release the image, move prod to it, and
only then release the chart.

A chart PR runs the tests on this repository's `main` against its chart, so `main` must
cope with each chart before it arrives. Row 11 does that for all of them (it answers the
consent page, sets the device cookie secret, and accepts either behaviour where the old and
new ones differ); the bump PRs carry only version pins. The branches that follow each chart
then require the new behaviour.

### To merge

| # | Repo | Branch | Contents | Needs |
|---|---|---|---|---|
| 1 | provider | `ci/pr-checks` | PR build and unit tests; compile against Keycloak 26.8.4 | — |
| 2 | provider | `fix/sso-fetch-time` | Password login records the Scoutnet fetch time | 1; then a provider release |
| 3 | theme | `ci/pr-checks` | PR lint and build; biome fixes | — |
| 4 | theme | `fix/error-page-actions` | The error page offers the way back | 3 |
| 5 | helm | `chore/align-keycloak-version` | appVersion 26.8.4 (chart 0.7.2) | — |
| 6 | helm | `fix/profile-scope-sub` | `sub` mapper on the profile scope (chart 0.7.3) | 5; then a chart release |
| 7 | scoutid-keycloak | `feat/e2e-foundation` | e2e suite, run on pull requests and as a reusable workflow, design docs | 2 and 6 released: tests pin those fixes and fail on the released versions |
| 8 | provider | `ci/e2e-on-pr` | PRs run the e2e suite with their jar | 2 and 7 |
| 9 | theme | `ci/e2e-on-pr` | PRs run the e2e suite with their jar | 3 and 7 |
| 10 | helm | `ci/e2e-on-pr` | PRs run the e2e suite with their chart | 6 and 7 |
| 11 | scoutid-keycloak | `test/upgrade-and-smoke` | Upgrade test from the previous release, browser smoke test, both in `e2e.yml`; tests that already pass with the charts of rows 14, 18 and 23 | 7 |
| 12 | provider | `feat/data-freshness` | Data freshness at login and token refresh (`scoutid-data-freshness` executor), security levels | 8 and 11; then a provider release |
| 13 | scoutid-keycloak | bump PR | `docker/Dockerfile` pins that provider release | 11, and 12 released; then an image release |
| 14 | helm | `feat/data-freshness` | Security level scopes, refresh client policy, session limits (chart 0.8.0) | 10, and 13 running in prod; then a chart release. Then set the *Post login flow* of each identity provider |
| 15 | scoutid-keycloak | `test/data-freshness` | Freshness e2e tests, design marked implemented | 13, and 14 released |
| 16 | provider | `feat/consent-default` | `scoutid-consent-on-create` executor: consent is switched on when a client is created | 12; then a provider release |
| 17 | scoutid-keycloak | bump PR | `docker/Dockerfile` pins the provider release with the consent executor | 15, and 16 released; then an image release |
| 18 | helm | `feat/consent-by-default` | Client policy that switches consent on for new clients, consent texts, `scripts/consent-audit.py` (chart 0.9.0) | 14, and 17 running in prod; then a chart release |
| 19 | scoutid-keycloak | `test/consent` | e2e: consent on first login, remembered per user, declined, switched off and on again, audit script; [consent.md](consent.md) | 17, and 18 released |
| 20 | provider | `feat/multi-account-1` | Multi-account login: device cookie, account chooser, log out all, `docs/multi-account.md` | 16; then a provider release |
| 21 | theme | `feat/multi-account-1` | Account chooser, signed out and ScoutID consent pages, translation and story checks | 9; then a theme release |
| 22 | scoutid-keycloak | bump PR | `docker/Dockerfile` pins the provider and theme releases of 20 and 21 | 19, and 20 and 21 released; then an image release |
| 23 | helm | `feat/multi-account-1` | The `ScoutID login` flow for every service, `scoutid-guardian-login` scope, required device cookie secret (chart 0.10.0) | 18, and 22 running in prod; then a chart release. **Every deployment needs the device cookie secret before it upgrades** |
| 24 | scoutid-keycloak | `test/multi-account-1` | e2e tests and overlay clients for multi-account login | 22, and 23 released |
| 25 | provider | `feat/token-encryption` | Stored Scoutnet tokens encrypted with `SCOUTID_TOKEN_KEY`, key rotation, revoked tokens deleted | 20; then a provider release |
| 26 | scoutid-keycloak | bump PR | `docker/Dockerfile` pins that provider release, together with the `SCOUTID_TOKEN_KEY` setting in `e2e/compose.yaml` (first commit of `test/token-encryption`: without it the remember-me tests fail) | 24, and 25 released; then an image release. **Do not move an environment to this image before it has the key (row 27)** |
| 27 | helm | `feat/token-encryption` | `scoutid.tokenKey`, required secret (chart 0.11.0) | 23, and 26 merged; then a chart release. **Every deployment needs the token key secret before it upgrades** |
| 28 | scoutid-keycloak | `test/token-encryption` | e2e tests for the encrypted tokens | 26, and 27 released |
| 29 | provider | `fix/scoutnet-reality` | What the real Scoutnet does: a dead token, a refused one, one app id per deployment | 25; then a provider release |
| 30 | scoutid-keycloak | bump PR | `docker/Dockerfile` pins that provider release | 28, and 29 released; then an image release |
| 31 | scoutid-keycloak | `test/external-scoutnet` | Recorded Scoutnet answers for the mock, `scoutnet-check.py` | 30 |
| 32 | helm | `feat/scoutnet-deployment-name` | `scoutid.deploymentName` | 27, and 30 running in prod; then a chart release |
| 33 | provider | `test/consolidate` | Fewer, broader unit tests | 29 |
| 34 | scoutid-keycloak | `test/consolidate` | Fewer, broader e2e scenarios, Keycloak quirks named | 31, and 32 released |
| 35 | scoutid-keycloak | `feat/demo` | A demo service for trying ScoutID by hand | 34 |

Rows 25 to 27 are the one exception to "image first" when deploying: create the token key secret in every
environment, upgrade to chart 0.11.0 (an older image ignores the key), and only then move to the image of row 26.
That image without a key stores and uses no Scoutnet tokens, so members with "remember me" would be asked for their
password.

### For review

Nothing above needs these. Each is decided on its own.

| Repo | Branch | Contents | Needs |
|---|---|---|---|
| scoutid-keycloak | `ci/image-gate` | The image is pushed only after the e2e suite passed | 35 |
| scoutid-keycloak | `ci/dependabot` | Dependabot (Keycloak checked daily), patch approval and auto-merge after a 3 day hold, overview comment, bump of our own jars, pinned actions and base images | `ci/image-gate`; admin setup in the README |
| provider, theme, helm | `ci/dependabot` | Dependabot and pinned actions; helm also an appVersion check | the top of that repository's rows above |
| scoutid-keycloak | `docs/promotion` | Release promotion to staging and prod | — |
| scoutid-keycloak | `ci/external-scoutnet` | Nightly check of the real Scoutnet | the test accounts as environment secrets (README) |
| deployment repo (private) | `ci/release-promotion` | Rehearsal and promotion PR workflows (phase 5) | 7 released |

### Reference, not merged

`ref/bankid-person-model/*` (provider, theme, helm, scoutid-keycloak, wiki): BankID login with person users, self
links and guardians, built and tested, kept for its code and tests. The `proto/multi-account` branches (provider,
theme) are the earlier design references.

## Open questions

- Who may approve minor/major upgrades, and in which channel should the approval
  overview appear?
- Should promotion to staging be automatic after merge, with prod staying a human
  step?
- GitHub Actions capacity for a Keycloak + Postgres environment per PR (standard
  runners should do).
