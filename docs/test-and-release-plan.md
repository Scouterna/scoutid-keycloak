# Test and release plan

**Status: phases 0–1 and most of phase 2 built on local branches, not yet
merged.** Goal: every new Keycloak version, and every
provider, theme or chart release, is built into a candidate image, tested end to
end, rehearsed on staging, and only then promoted to production. New features,
starting with multi-account login, are built on this foundation.

## Decisions

| # | Decision |
|---|---|
| T1 | The end-to-end suite and its mocks live in this repo, under `e2e/`. Other repos' CI calls it through a reusable workflow. |
| T2 | Integration tests run against a **mock Scoutnet** by default. A separate, smaller suite runs against an **external Scoutnet test instance** with dedicated test accounts (secrets in CI). |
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
 → external Scoutnet suite against dev (and nightly)
 → bot PR to infra: rehearse on staging, then a second PR moves prod (human merge)
```

Provider, theme and chart PRs call the same e2e workflow with their candidate
artifact (jar or chart) built into a candidate image.

## Phases

| Phase | Work | Effort |
|---|---|---|
| 0 | PR CI (build + unit tests) in provider and theme; align the Keycloak version across image, provider and chart | ½ day |
| 1 | `e2e/` in this repo: compose environment (T5), mock Scoutnet, fake BankID, test clients overlay, HTTP e2e suite for today's behaviour (password login, claims, cookie re-auth with stored token, profile sync); runs on every PR and before `latest` moves | 2–3 days |
| 2 | Dockerfile build args for candidate jars; reusable workflow for provider/theme/chart PRs; Renovate with the T3 policy and the approval overview | 1–2 days |
| 3 | Upgrade test from the previous release (`e2e/run.sh upgrade`); browser smoke test (`e2e/run.sh smoke`); both wired into `e2e.yml`. Built on `test/upgrade-and-smoke` | 2–3 days |
| 4 | External Scoutnet suite with test accounts | 1 day, when accounts exist |
| 5 | Staging rehearsal and prod promotion PRs to infra | 1–2 days |

Then multi-account login is built in production quality on top, each step with
its tests in the suite: (1) several accounts in one browser and the two login
methods, (2) person users with BankID and self links, (3) guardian links. The
prototype on `proto/multi-account` in the provider and theme repos is the
reference; its design is `scoutid-keycloak-provider/docs/multi-account-login-plan.md`.

## Open questions

- Who may approve minor/major upgrades, and in which channel should the approval
  overview appear?
- Should promotion to staging be automatic after merge, with prod staying a human
  step?
- GitHub Actions capacity for a Keycloak + Postgres environment per PR (standard
  runners should do).
