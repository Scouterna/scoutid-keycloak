# ScoutID end-to-end tests

Tests the real ScoutID image before it is released: the image built from `docker/Dockerfile`, Postgres,
`start --optimized`, a mock Scoutnet and a fake BankID realm. The realm is configured by
keycloak-config-cli from the Helm chart's `scoutid-config/` (unchanged), then by a small test
overlay (`overlay/`: a test client and the fake BankID identity provider). See
`docs/test-and-release-plan.md` for the decisions behind this.

## Run

Needs Docker with Compose, Python 3 and a checkout of `scoutid-keycloak-helm`.

```bash
e2e/run.sh                 # full clean run: build the image, start everything, test, tear down (as in CI)
e2e/run.sh -k claims       # extra arguments go to `python -m unittest` (e.g. -k, -f)

e2e/run.sh up              # build, start and configure; leave it running
e2e/run.sh test [args]     # only the tests, against the running stack (about 45 s; repeatable)
e2e/run.sh down            # remove the stack
```

To run a subset, give names of modules, classes or tests; each is matched as a substring of the test id
(`unittest -k`):

```bash
e2e/run.sh test test_claims
e2e/run.sh test test_login test_session
```

The built image is tagged `scoutid-keycloak:e2e`, or `scoutid-keycloak:e2e-$COMPOSE_PROJECT_NAME` when that is
set, so stacks running side by side keep their own images.

## Fast loop while developing

Local only; CI and every run above build the jars into the image and use `start --optimized`, so run one of
those before trusting a change. The dev stack starts from the image with the released jars, mounts yours, and
runs a plain `start`, which re-augments Keycloak when it boots:

```bash
export PROVIDER_JAR=/path/to/provider.jar   # THEME_JAR and SCOUTID_HELM_DIR likewise, all optional
e2e/run.sh dev up                           # once; the jar and chart paths are fixed here
# rebuild the jar, or edit the chart's scoutid-config/ or overlay/, then:
e2e/run.sh dev reload                       # restart Keycloak; re-run config-cli if the realm config changed (about 1 min)
e2e/run.sh test test_login
e2e/run.sh down
```

Users and other data survive a `reload`. Removing something from the realm config does not necessarily
remove it from the running realm; start over with `dev up` for that.

Each test resets its own state (mock Scoutnet fixtures, Keycloak sessions, the test users), so `test` can be
repeated. Realm config changes need a new `up`.

Options (environment): `SCOUTID_HELM_DIR` (default `../scoutid-keycloak-helm`; point it at a chart checkout to
test a chart change), `PROVIDER_JAR` / `THEME_JAR` (build the image with a locally built jar instead of the
released one; not with `SCOUTID_IMAGE`), `SCOUTID_IMAGE` (test an existing image instead of building),
`KEEP=1` (leave a full run's environment up), `KEYCLOAK_PORT` (8280), `SCOUTNET_PORT` (8291), and
`KEYCLOAK_TAG`, `SCOUTNET_PROVIDER_VERSION`, `SCOUTID_THEME_VERSION` as Dockerfile build args. On failure the
container logs are in `e2e/logs/`.

Mock Scoutnet's admin endpoints (`GET /admin/state`, `POST /admin/rename/<key>`, `revoke-tokens/<key>`,
`outage`, `reset`) are on `http://localhost:8291`. Keycloak is on `http://localhost:8280` (admin / admin).

## Covered today

One file per area under `tests/`:

| Area | File | What |
|---|---|---|
| login | `test_login.py` | password login by member number, personnummer, email; wrong password, unknown user, non-member, Scoutnet outage refused |
| claims | `test_claims.py` | ID token, access token and userinfo claims, memberships, no personnummer in tokens; `sub` for a client with only profile and email |
| remember-me | `test_remember_me.py` | stored persistent token, cookie re-auth, profile refresh from Scoutnet, revoked token and outage fall back to the password form |
| session | `test_session.py` | SSO cookie, logout, refresh token |
| fake BankID | `test_bankid_mock.py` | the fake IdP is registered and issues `personnummer` and an opaque `sub` |

## Add a test

Add a `test_<area>.py` with `unittest` classes, using `tests/lib.py`: `Browser` (one cookie jar; `login`,
`login_tokens`, `authorize`, `logout`), `mock(...)` (control the mock Scoutnet), `kc_admin(...)` (Keycloak
admin API) and `reset_world(...)` (fresh fixtures, no sessions, given users deleted). Fixture people are in `mock-scoutnet/fixtures.js`;
their personnummer are born 1900 with a wrong check digit so they cannot be real. Keep the stdlib-only rule.

## CI

`.github/workflows/build-image.yml` builds a candidate image, calls `e2e.yml`, and only on main (and version
tags) pushes the same image. `e2e.yml` is a reusable workflow (`workflow_call`) for other repos; its `provider-jar-artifact` and
`theme-jar-artifact` inputs build candidate jars into the image. The image build uses the GitHub Actions layer cache.
