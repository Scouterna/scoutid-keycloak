# ScoutID end-to-end tests

Tests the real ScoutID image before it is released: the image built from `docker/Dockerfile`, Postgres,
`start --optimized`, a mock Scoutnet and a fake BankID realm. The realm is configured by
keycloak-config-cli from the Helm chart's `scoutid-config/` (unchanged), then by a small test
overlay (`overlay/`: a test client and the fake BankID identity provider). See
`docs/test-and-release-plan.md` for the decisions behind this.

## Run

Needs Docker with Compose, Python 3 and a checkout of `scoutid-keycloak-helm`.

```bash
e2e/run.sh                 # full clean run: build the image, start everything, test, browser smoke test, tear down (as in CI)
e2e/run.sh -k claims       # extra arguments go to `python -m unittest` (e.g. -k, -f); no smoke test then

e2e/run.sh up              # build, start and configure; leave it running
e2e/run.sh test [args]     # only the tests, against the running stack (about 45 s; repeatable)
e2e/run.sh smoke           # only the browser smoke test (about 30 s), against the running stack
e2e/run.sh upgrade [TAG]   # the upgrade test, its own clean run (see below); TAG defaults to the latest release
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

Mock Scoutnet's answers are built from recordings of the real one (see below). Its admin endpoints (`GET /admin/state`, `POST /admin/rename/<key>`, `revoke-tokens/<key>`,
`remove-member/<key>`, `outage` (optionally with a `status`), `delay`,
`issued-tokens`, `reset`) are on `http://localhost:8291`. Keycloak is on `http://localhost:8280` (admin / admin).

## Covered today

One file per area under `tests/`:

| Area | File | What |
|---|---|---|
| login | `test_login.py` | password login by member number, personnummer, email; wrong password, unknown user, non-member, Scoutnet outage refused |
| claims | `test_claims.py` | ID token, access token and userinfo claims, memberships, no personnummer in tokens; `sub` for a client with only profile and email |
| remember-me | `test_remember_me.py` | stored persistent token, the deployment's app id and name, cookie re-auth, profile refresh from Scoutnet, revoked token falls back to the password form, outage keeps the stored data |
| token encryption | `test_token_encryption.py` | no issued token in a database dump or `kc.sh export`, a value copied to another user, clear text encrypted on use, a revoked token deleted (any other refusal keeps it, also a 401 without Scoutnet's error body), key rotation, no key, a short key (restarts Keycloak, reads and writes the database with `docker exec`) |
| data freshness | `test_freshness.py` | refresh and offline tokens, silent auth, security levels, outage, its cap and backoff, timeout, rejected and missing key, removed member, `max_age`, token exchange, identity provider login, concurrent refreshes |
| session | `test_session.py` | SSO cookie, logout, refresh token |
| consent | `test_consent.py` | a client created like a human does (no `consentRequired`) asks on first login, remembers per user, decline gives `access_denied`; the client policy acts on creation only, so switching consent off sticks; built-ins untouched; `consent-audit.py` from the chart. `Browser` accepts consent by default (`browser.consent = None` to see the page) |
| multi-account | `test_multi_account.py` | the one login of every service: single account silent, several accounts, the chooser and its remove mode, log out all, `kc_idp_hint`, guardian login scope, prompts and `login_hint`, bindings, signed out and expired accounts, `max_age`, a declined login, tampered and forged device cookie, consent, remember-me, the account list and leaving after a browser restart; includes the canary for the cookie-provider workaround (D30) |
| SAML | `test_saml.py` | the same login for SAML services: chooser, `IsPassive` (silent or `NoPassive`), `ForceAuthn`, a `Subject` hint, restarting a login (unsigned test client `e2e-saml-client`) |
| fake BankID | `test_bankid_mock.py` | the fake IdP is registered and issues `personnummer` and an opaque `sub` |

## Browser smoke test

`smoke/test_smoke.py` drives the real login page with Playwright, in the pinned
`mcr.microsoft.com/playwright/python` container on the host network (needs `pip` access once per run):
the ScoutID theme renders (no Keycloak default theme), and a password login with remember-me unchecked, sharing on the consent page,
lands on the test client and logs out. Two tests; everything else is covered by the HTTP suite.
`SMOKE=0` skips it in a full run.

## Upgrade test

`e2e/run.sh upgrade [FROM_TAG]` starts the released image `ghcr.io/scouterna/scoutid-keycloak:FROM_TAG`
(default: the latest GitHub release; `PREVIOUS_IMAGE` overrides the image) with Postgres and the chart it was
deployed with (`FROM_CHART_REF`, default the latest `scoutid-keycloak-helm` release, cloned; or `FROM_CHART_DIR`),
then in these steps (`upgrade/test_before.py`, `test_after.py`, `test_noop.py`):

1. on the previous release, with the previous chart and only the basic test overlay
   (`upgrade/overlay/`): a member logs in with remember-me (so a `scoutnet-token` credential is stored; an SSO
   session and a refresh token exist), and a person user logs in through the fake BankID;
2. the candidate image starts on the same database and keycloak-config-cli applies the candidate chart
   (`SCOUTID_HELM_DIR`) and the full test overlay, a real migration. Both users, their credential ids and types,
   attributes and the BankID link are unchanged; the refresh token and the SSO cookie still work (Keycloak 26
   persists user sessions in the database), and with the profile fetch due the stored Scoutnet token is used
   successfully;
3. the candidate realm config runs a second time: it succeeds and the realm export is identical (a no-op).

It is a separate run so the normal suite stays fast (about 3 min on top of the image build).

## Real Scoutnet

`mock-scoutnet/responses/` holds answers of the real Scoutnet, one file per endpoint and case (status, content
type, body), with every personal value replaced. The mock builds what it says from them, and the provider's tests
parse copies of them. How tokens behave (bound to the `User-Agent`, revoked by later logins) is modelled
in `mock-scoutnet/server.js`.

`scoutnet-check.py` asks the real Scoutnet and fails, naming keys and types, when status codes, shapes or token
behaviour differ from the recordings. It takes a few seconds and needs no Keycloak. Run it on demand, not on
pull requests; `tests/test_scoutnet_mock.py` runs it against
the mock.

```bash
e2e/scoutnet-check.py                # with the accounts in ~/.config/scoutid/scoutnet-test.env
e2e/scoutnet-check.py --revocation   # by hand: what a token revoked on the profile page gets (no API for it)
```

The accounts file is plain `KEY=VALUE` without quoting (mode 600; do not `source` it, the password may hold shell
characters), with `SCOUTNET_TEST_ADULT_USERNAME`, `SCOUTNET_TEST_MINOR_USERNAME` (member numbers) and
`SCOUTNET_TEST_PASSWORD` (both accounts).

When Scoutnet has changed: edit the recording (never commit real values), make the mock and the provider cope,
and copy the file to the provider's `src/test/resources/scoutnet/`.

## Add a test

Add a `test_<area>.py` with `unittest` classes, using `tests/lib.py`: `Browser` (one cookie jar; `login`,
`login_tokens`, `authorize`, `logout`), `mock(...)` (control the mock Scoutnet), `kc_admin(...)` (Keycloak
admin API) and `reset_world(...)` (fresh fixtures, no sessions, given users deleted). Fixture people are in `mock-scoutnet/fixtures.js`;
their personnummer are born 1900 with a wrong check digit so they cannot be real. Keep the stdlib-only rule.

## CI

`.github/workflows/e2e.yml` runs on every pull request of this repository: it builds the image from the PR, runs the
suite and smoke test, then the upgrade test from the latest release (skipped when there is no release). It is also a
reusable workflow (`workflow_call`) for the other repos; its `provider-jar-artifact` and `theme-jar-artifact` inputs
build candidate jars into the image, and `upgrade-test: false` leaves out the upgrade test.
