# Sessions and data freshness

**Status: design, not built.** Separates *how long a user stays logged in* from
*how fresh the data in tokens is*. Applies to every service, and is the first
production feature to build on the e2e foundation (see
[test-and-release-plan.md](test-and-release-plan.md)), before multi-account login.

## Problem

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
| S1 | Default data freshness is **60 minutes**: data in any issued token is at most 60 minutes old. |
| S2 | Freshness is enforced **when a token is issued** (login, silent auth, refresh token, offline token), not only in the browser login flow. If data is older than the client's freshness, fetch from Scoutnet first (short timeout; on timeout keep the stored data, on a rejected token fail the refresh). |
| S3 | Each client has a **security level** that sets freshness and session limits together (table below). Default `standard`. |
| S4 | **Without remember-me** no Scoutnet token is stored, and the ScoutID session lasts the freshness window: **60 minutes**, then a password again. Remember-me is the way to stay logged in longer; the login page should make that clear. |
| S5 | **With remember-me**: **30 days** (NIST SP 800-63B-4 recommends reauthentication at most every 30 days for single-factor logins). 90 days may be revisited once BankID and "sign out other devices" exist. |
| S6 | **Offline tokens** stay available but opt-in per client (`offline_access` optional, not default), with safer limits: idle ~30 days, max 60–90 days. The freshness check (S2) applies to them. |
| S7 | Services that keep their own session (e.g. the Joomla plugin) should re-check periodically with a refresh-token call: fresh roles, and the local session ends when the ScoutID session or account is gone. Goes in the service guide. |
| S8 | **Two separate concepts**, today conflated in "remember me": (a) *stay logged in on this device* — how long the browser session lasts; (b) *keep a Scoutnet key* — a stored persistent Scoutnet token so ScoutID can keep an account's data fresh without a password. |
| S9 | **Password login:** (a) and (b) go together, as one choice. Without remember-me: no key, 60-minute session (S4). With remember-me: key stored, 30-day session (S5). |
| S10 | **BankID (e-ID) login:** (b) is mandatory and is tied to the **link**, not to a browser session: the key for each linked member account is stored when the link is created and deleted when the link is removed. (a) is the user's own choice for the BankID session in this browser, like for passwords. The linked-accounts page states that ScoutID holds a key for each linked account. Once Scoutnet's link endpoint can fetch linked accounts' profiles, per-account keys for e-ID links are no longer needed. |

## Security levels (S3)

| Level | Freshness | Client session | For |
|---|---|---|---|
| `low` | 24 h *(proposal)* | long, the service's choice | public, no secrets, can't refresh itself |
| `standard` | 60 min | follows the ScoutID login | most member services |
| `high` | 10–15 min *(proposal)* | short (e.g. 8 h max) and recent login required (`max_age`) | admin tools, anything that changes data |

Freshness is read by the token-issuance hook from a client attribute; session
limits use Keycloak's per-client session and token settings.

## Fixes along the way

- Record the fetch time on password login, so SSO re-auth within the window does
  not refetch or ask for a password.
- A client that lists its scopes explicitly without `basic` (e.g. only `profile`
  and `email`) gets access tokens without `sub` (found by the e2e suite; the realm
  defaults themselves are fine). Fixed by giving the `profile` scope a `sub`
  mapper in the chart.

## Open

- Exact numbers for `low` and `high`, and the offline limits.
- Where the class is set: client attribute via the admin GUI.
