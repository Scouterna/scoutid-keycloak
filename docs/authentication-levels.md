# Authentication levels

**Status: proposal, not built.** Lets a service require a stronger login than a
Scoutnet password, without every service implementing it.

## How OIDC does it

- The service asks for a level with `acr_values` in the authorization request
  (or as an essential `acr` claim), and may require a recent login with `max_age`.
- The ID token carries `acr` (the level achieved) and may carry `amr` (methods
  used, e.g. `pwd`, `otp`, `hwk`).
- **The service must check `acr` in the ID token.** A request parameter can be
  stripped by an attacker; only the signed token proves the level.
- Keycloak maps `acr` values to levels of authentication (LoA) and runs a
  step-up flow when a higher level is needed. Since 26.1 each client can also have
  a **Minimum ACR value**, enforced by Keycloak, so simple services get the
  guarantee without sending or checking anything.

## Proposed levels

| `acr` | LoA | Satisfied by |
|---|---|---|
| `pwd` | 1 | Scoutnet password |
| `mfa` | 2 | BankID; later Scoutnet-registered TOTP, passkey |

BankID could later also map to the Swedish LoA3 value
(`http://id.elegnamnden.se/loa/1.0/loa3`) for services that ask for it.

## With multi-account login

- A session records its level. The chooser shows accounts below the service's
  required level greyed out, with a step-up action ("Logga in med BankID").
- A member account reaches `mfa` through a BankID **self link**: a BankID login of
  the person who owns the account.
- Guardian sessions get the level of the parent's login.

## Methods

- **BankID**: first `mfa` method (fake BankID in the e2e suite until a realistic
  test environment exists).
- **TOTP**: members already register TOTP in Scoutnet; ScoutID would verify it
  through Scoutnet (needs a Scoutnet API), not keep its own secrets.
- **Passkeys**: supported in Keycloak since 26.4. A passkey is a primary,
  passwordless login.

**Constraint:** every passwordless or step-up login still needs current Scoutnet
data. Without a password, ScoutID can only fetch it with a stored Scoutnet token
(remember-me) or, later, Scoutnet's service endpoint for linked accounts. This
ties into [sessions-and-freshness.md](sessions-and-freshness.md).

## Open

- Level names (`pwd`/`mfa`, numeric, or Swedish LoA URIs).
- Whether passkeys count as `mfa` (Keycloak treats a passkey as covering 2FA).
- Scoutnet API for TOTP verification.
