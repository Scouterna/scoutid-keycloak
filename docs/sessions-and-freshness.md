# Sessions and data freshness

**Status: S1–S6 implemented** on local branches (see [Implementation](#implementation)
and the merge order in [test-and-release-plan.md](test-and-release-plan.md)); S7 is
described in the service guide, S8–S10 are not built. Separates *how long a user stays logged in* from
*how fresh the data in tokens is*. Applies to every service, and is the first
production feature built on the e2e foundation (see
[test-and-release-plan.md](test-and-release-plan.md)).

## Problem

Before this work:

Three clocks run today and nothing ties them together:

| Clock | Today | Decides |
|---|---|---|
| ScoutID login | 1 day; 30 days with remember-me | when a password is needed again |
| Data freshness | Scoutnet re-fetch at most every 60 min, only when a browser passes through the login flow with a stored token | how current names, groups and roles are |
| Service session | each service's own; e.g. the Joomla plugin keeps its own login | how long a service trusts what it got |

Refresh-token and offline-token grants never run the login flow, so their data is
only as fresh as the user's last browser login anywhere. A user without
remember-me has no stored Scoutnet token, so their data cannot be refreshed at
all. A member removed in Scoutnet keeps their roles until something triggers a
fetch.

Bug found by the e2e suite: the password login never records the fetch time
(`scoutnet_last_fetch` is only written by the cookie authenticator), so after a
login without remember-me the next SSO re-auth sees a fetch as due, has no token,
and asks for the password again. With remember-me, the first re-auth always
re-fetches regardless of the interval.

## Decisions

| # | Decision |
|---|---|
| S1 (implemented) | Default data freshness is **60 minutes**: data in any issued token is at most 60 minutes old. |
| S2 (implemented) | Freshness is enforced **when a token is issued** (login, silent auth, refresh token, offline token), not only in the browser login flow. If data is older than the client's freshness, fetch from Scoutnet first (short timeout; without an answer keep the stored data up to a cap, on a refusal fail the refresh). |
| S3 (implemented) | Each client has a **security level** that sets freshness and session limits together (table below). Default `standard`. |
| S4 (implemented) | **Without remember-me** no Scoutnet token is stored, and the ScoutID session lasts the freshness window: **60 minutes**, then a password again. Remember-me is the way to stay logged in longer; the login page should make that clear. |
| S5 (implemented) | **With remember-me**: **30 days** (NIST SP 800-63B-4 recommends reauthentication at most every 30 days for single-factor logins). 90 days may be revisited once BankID and "sign out other devices" exist. |
| S6 (implemented) | **Offline tokens** stay available but opt-in per client (`offline_access` optional, not default), with safer limits: idle ~30 days, max 60–90 days. The freshness check (S2) applies to them. |
| S7 | Services that keep their own session (e.g. the Joomla plugin) should re-check periodically with a refresh-token call: fresh roles, and the local session ends when the ScoutID session or account is gone. Goes in the service guide. |
| S8 | **Two separate concepts**, today conflated in "remember me": (a) *stay logged in on this device* — how long the browser session lasts; (b) *keep a Scoutnet key* — a stored persistent Scoutnet token so ScoutID can keep an account's data fresh without a password. |
| S9 | **Password login:** (a) and (b) go together, as one choice. Without remember-me: no key, 60-minute session (S4). With remember-me: key stored, 30-day session (S5). |
| S10 | **BankID (e-ID) login:** (b) is mandatory and is tied to the **link**, not to a browser session: the key for each linked member account is stored when the link is created and deleted when the link is removed. (a) is the user's own choice for the BankID session in this browser, like for passwords. The linked-accounts page states that ScoutID holds a key for each linked account. Once Scoutnet's link endpoint can fetch linked accounts' profiles, per-account keys for e-ID links are no longer needed. |

## Security levels (S3)

| Level | Default client scope | Freshness | Client session | For |
|---|---|---|---|---|
| `low` | `scoutid-level-low` | 24 h *(proposal)* | long, the service's choice | public, no secrets, can't refresh itself |
| `standard` | none | 60 min | follows the ScoutID login | most member services |
| `high` | `scoutid-level-high` | 15 min *(proposal)* | short (e.g. 8 h max) and recent login required (`max_age`) | admin tools, anything that changes data |

The level is a client scope because the admin console can set it (client → Client
scopes), unlike a client attribute. With both scopes, `high` wins. The minutes are
the realm attributes `scoutid.freshness.{low,standard,high}.minutes` in the chart.

Session limits of the `high` level are Keycloak's per-client settings, not code:
*Client session idle/max* under the client's **Advanced** tab, and `max_age` in the
client's authorization requests.

Planned, not built: `high` requires two-factor authentication
([authentication-levels.md](authentication-levels.md)) and can ask for a step-up at each login.

## Implementation

Two hooks in the provider cover the ways a token is issued:

| Path | Hook |
|---|---|
| Login, silent auth, and the code exchange that follows | `scoutid-account-chooser` (before multi-account: `scoutnet-cookie-authenticator`): fetches when the data is older than both the flow's interval and the client's freshness. The password login is a fetch itself. A request that demands a new login (`prompt=login`, an exceeded `max_age`, SAML `ForceAuthn`) gets the password form. |
| Identity provider logins (for example Microsoft, also via `kc_idp_hint`) | `scoutid-freshness-check` in the chart's `ScoutID post broker login` flow, which an admin sets as each provider's *Post login flow*. Without it such a login issues the stored data. |
| Refresh tokens and offline tokens | Client policy executor `scoutid-data-freshness` on `TOKEN_REFRESH`, applied to every client by `06-client-policies.yaml` in the chart |
| Token exchange | Refused by the same executor (`invalid_request`): ScoutID does not use it, and it would issue tokens from the stored data. |

Why a client policy executor: Keycloak calls it in `RefreshTokenGrantType` before the
refresh token is processed and before the user is loaded, and it can fail the request
with an OAuth error. The provider fetches and saves in separate transactions, so the
request then loads the updated user and every claims mapper sees the new data. The
alternatives were worse: a protocol mapper runs after the user is loaded, only for
clients that have it, and cannot refuse cleanly; an event listener runs after the
token is made; replacing the grant type or the refresh-token provider copies more of
Keycloak's internals.

- Concurrent refreshes of one user share one fetch (per Keycloak node).
- Each Scoutnet request gets 3 seconds for its whole answer, and concurrent waiters no longer.
- **No answer** (timeout, 5xx, 429): the stored data is used, up to a hard cap on its age, set
  per level by the realm attributes `scoutid.freshness.<level>.cap.minutes`. The defaults can be
  changed by the maintainer: `standard` 24 h, `low` 7 days, `high` none (a high level service fails as
  soon as fresh data is due and cannot be fetched). The user is then not asked about again for
  2 minutes, and a node runs at most 8 such fetches at once.
- **Refused** (the key, or any request with a 4xx other than 429, after trying to renew the key):
  no token is issued from the stored data. The stored key is deleted only if it is revoked (renewing it is
  answered 401 or 403). It is encrypted in the database (provider README, "Stored Scoutnet tokens"); without the
  encryption key none is stored or used.
- Every refusal of a refresh is `invalid_grant`: no stored key, a refused key, a removed member,
  and data past the cap. A service should then end its local session. At login and silent
  authentication the same cases give the password form, or `login_required` with `prompt=none`.
- Users without a Scoutnet member number (local accounts) are not checked.

Not checked: CIBA, which ScoutID does not use. It issues tokens from the stored data.

**Upgrade risk.** The client policy SPI is internal to Keycloak (it logs
`KC-SERVICES0047` at startup). The hook relies on the `TOKEN_REFRESH` event, its
`TokenRefreshContext`, and on nothing loading the user before it. A change there
either breaks the build or makes `e2e/tests/test_freshness.py` fail; run it on every
Keycloak upgrade.

## Fixes along the way

- Record the fetch time on password login, so SSO re-auth within the window does
  not refetch or ask for a password.
- A client that lists its scopes explicitly without `basic` (e.g. only `profile`
  and `email`) gets access tokens without `sub` (found by the e2e suite; the realm
  defaults themselves are fine). Fixed by giving the `profile` scope a `sub`
  mapper in the chart.

## Services that keep their own session (S7)

A service with its own login session (for example the Joomla plugin) only learns of
changes when it asks. It should keep the refresh token and use it periodically, for
example on the first request after the access token has expired: take names and roles
from the new tokens, and end the local session when the call fails with
`invalid_grant`. That happens when the ScoutID session has ended, the account is
disabled, or ScoutID can no longer keep its data fresh. On other errors, keep the
session and try again later. To stay signed in past the ScoutID session, the service
needs `offline_access` (S6); refreshing then still requires the user to have ticked
"remember me".

## Open

- Exact numbers for `low` and `high`, and the offline limits (30 days idle, 60 days
  max are set).
- The status Scoutnet really returns for a revoked or expired key: 401/403 is assumed
  (and any 4xx except 429 when renewing it).
- Whether the outage caps above are right.
- The login page should say what "remember me" does (S4).
