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
- `build-image.yml` pushes `sha-*`, semver tags and `latest` only for `main` and
  version tags, after the e2e suite passed on the built image.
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
 → deployment repo, by schedule or on release: bot PR "rehearse X on staging" (patch: may
   auto-merge when its checks pass, opt-in; minor/major: human merge)
 → staging runs X → automated reachability checks → bot PR "move prod to X" (human merge)
```

The promotion logic lives in the private deployment repository, not here: it finds
the newest release newer than prod, edits that repository's environment config,
and opens the PRs. This repo only publishes releases (and may notify the
deployment repo of one, so it need not wait for the next scheduled run). Checks
that need no cluster access are automated; confirming the served image tag and
the manual first-boot checklist stay with the human who merges the prod PR.

Provider, theme and chart PRs call the same e2e workflow with their candidate
artifact (jar or chart) built into a candidate image.

## Phases

| Phase | Work | Effort |
|---|---|---|
| 0 | PR CI (build + unit tests) in provider and theme; align the Keycloak version across image, provider and chart | ½ day |
| 1 | `e2e/` in this repo: compose environment (T5), mock Scoutnet, fake BankID, test clients overlay, HTTP e2e suite for today's behaviour (password login, claims, cookie re-auth with stored token, profile sync); runs on every PR and before `latest` moves | 2–3 days |
| 2 | Dockerfile build args for candidate jars; reusable workflow for provider/theme/chart PRs; Renovate with the T3 policy and the approval overview | 1–2 days |
| 3 | Upgrade test from the previous release (`e2e/run.sh upgrade`); browser smoke test (`e2e/run.sh smoke`); both wired into `e2e.yml`. Built on `test/upgrade-and-smoke` | 2–3 days |
| 4 | Recorded Scoutnet answers for the mock, and a check of them with test accounts (`scoutnet-check.py`). Built on `test/external-scoutnet` | 1 day |
| 5 | Staging rehearsal and prod promotion PRs in the deployment repo (built on a local branch, pending push access; patch auto-merge is an opt-in flag, default off) | 1–2 days |

Then multi-account login is built in production quality on top, each step with
its tests in the suite: (1) several accounts in one browser and the two login
methods, (2) person users with BankID and self links, (3) guardian links. The
prototype on `proto/multi-account` in the provider and theme repos is the
reference; its design is `scoutid-keycloak-provider/docs/multi-account-login-plan.md`.

## Merge plan

Merged on `main`: the e2e foundation with the smoke and upgrade tests (this repository); PR checks and e2e on PRs in
the provider and the theme; data freshness in the provider (release 1.1.0); the theme's error-page fix. The rest goes
in one PR per repository. The suite on the final combination is what gives certainty, so the intermediate states are
not merged one by one.

| Step | Repository | PR from | Then |
|---|---|---|---|
| 1 | provider | `test/consolidate` | release |
| 2 | theme | `feat/multi-account-1` | release |
| 3 | helm | `feat/scoutnet-deployment-name` | release the chart after the image of step 4 |
| 4 | scoutid-keycloak | `feat/demo` | a commit pins the releases of steps 1 and 2; the PR runs the full suite, smoke and upgrade test; release the image |

Until step 3 is merged, `e2e/helm-ref` names `feat/scoutnet-deployment-name`, so the suite tests against that chart.
Set it back to `main` when step 3 is merged.

**Deploying:** the chart refers to the provider's authenticators and policies by name, so it needs the new image. The
new image needs `SCOUTID_TOKEN_KEY`, which the new chart passes in; without it the image stores and uses no Scoutnet
tokens, and members with "remember me" are asked for their password. So move the image and the chart in the same
deployment change. Before that, create the secrets in every environment: `SCOUTID_DEVICE_COOKIE_SECRET` and
`SCOUTID_TOKEN_KEY` (chart docs), and in dev and staging set `scoutid.deploymentName`.

### For review

Nothing above needs these. Each is decided on its own.

| Repo | Branch | Contents | Needs |
|---|---|---|---|
| scoutid-keycloak | `ci/image-gate` | The image is pushed only after the e2e suite passed | step 4 |
| scoutid-keycloak | `ci/dependabot` | Dependabot (Keycloak checked daily), patch approval and auto-merge after a 3 day hold, overview comment, bump of our own jars, pinned actions and base images | `ci/image-gate`; admin setup in the README |
| provider, theme, helm | `ci/dependabot` | Dependabot and pinned actions; helm also an appVersion check and the release-tag docs | the PR of that repository above |
| scoutid-keycloak | `docs/promotion` | Release promotion to staging and prod | — |
| scoutid-keycloak | `ci/external-scoutnet` | Nightly check of the real Scoutnet | the test accounts as environment secrets (README) |
| deployment repo (private) | `ci/release-promotion` | Rehearsal and promotion PR workflows (phase 5) | step 4 released |

### Reference, not merged

`ref/bankid-person-model/*` (provider, theme, helm, scoutid-keycloak, wiki): BankID login with person users, self
links and guardians, built and tested, kept for its code and tests. The `proto/multi-account` branches (provider,
theme) are the earlier design references.

## Open questions

- Who may approve minor/major upgrades, and in which channel should the approval
  overview appear?
- Should promotion to staging be automatic after merge, with prod staying a human
  step? Phase 5 opens the staging PR automatically; only patch releases may
  auto-merge it, and only if the opt-in flag is set.
- GitHub Actions capacity for a Keycloak + Postgres environment per PR (standard
  runners should do).
