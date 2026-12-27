# Consent

**Status: built (chart 0.9.0, with a provider release that has `scoutid-consent-on-create`).** The first time a user logs in to a service, ScoutID asks
"share this data with *service*?". The answer is remembered per user and service.

## Decision

What matters is the default. Services are created by hand in the admin console, so a switch
someone must remember is not enough: **a new client gets "Consent required" switched on**.
After that the client's own switch is the only setting, and an admin may switch it off.

The helm chart declares a **client policy** (`scoutid-config/06-client-policies.yaml`) with the
provider's executor `scoutid-consent-on-create`. It sets `consentRequired` when a client is
created through the admin API (console, keycloak-config-cli, scripts) or dynamic registration,
and does nothing on updates.

Keycloak 26.8.4's own `consent-required` executor cannot do this: with `auto-configure` it
forces the switch on at every update, and without it, it rejects clients without consent at
both creation and update.

Checked in the Keycloak source and by the e2e tests:

- A policy needs one condition that votes yes; `client-updater-context` with every source
  matches all creations.
- The built-in clients exist before the policy, and keycloak-config-cli only updates them, so
  they are never switched.
- Dynamic client registration is not configured by the chart; Keycloak's defaults apply:
  anonymous registration is refused by the Trusted Hosts policy, and a client registered with
  an initial access token gets consent.
- Creating a client from config-cli is a creation too: `consentRequired: false` in the file is
  overridden then. It applies the next time that file is imported, and config-cli skips an
  unchanged file.
- A realm import or partial import does not run client policies, and clients that existed
  before the policy are not touched. The [audit](#audit) lists those that do not ask.

## Switching consent off

**Default: every service asks.** Switch it off only for a first-party service that already
receives the same data from Scoutnet's back-end, so that asking the user protects nothing.
The ScoutID admins decide this per service. A service that wants more than it already gets
that way keeps consent on.

In the admin console (realm `scoutid`): **Clients** → the service → **Settings** →
**Consent required** off → **Save**. It stays off. To end it, switch **Consent required** on
and **Save**. A new client is always created with consent on; switch it off afterwards.

This is a default against forgetting, not a security boundary: anyone with `manage-clients`
can change clients and policies. Admin events record who changed a client.

### Audit

```bash
KC_ADMIN_PASSWORD=... scripts/consent-audit.py --url https://id.example.se   # in scoutid-keycloak-helm
```

It lists the clients that users log in to without being asked, and changes nothing. Compare
the list with the decisions made. Run it once after the upgrade, to find the clients that
existed before.

## Scopes

The current scopes stay as they are for now. `profile` (including date of birth) and `email`
are the basic set; `phone` and `scoutnet-memberships` are extra. A full review of the scope
grouping (for example date of birth as extra knowledge) is deferred. The `roles` scope is not
shown on the consent screen: those are Keycloak roles, not Scoutnet roles, and users confuse
them with their memberships (Scoutnet roles belong to `scoutnet-memberships`).

`preferred_username` comes from `profile`, not from `openid`. The public wiki says otherwise
and needs correcting when this is merged.

## What the user sees

The scopes with "Display on consent screen" are listed with their consent text. All ScoutID
scopes have Swedish and English texts (realm `localizationTexts`, keys `scoutidConsent*`).
A later request for a new scope asks again. Users can withdraw consent in the account
console (Applications). A silent `prompt=none` request from a service without consent returns
`consent_required`.

The theme has its own `login-oauth-grant` page, which also says which account is consenting (theme
releases without it show Keycloakify's default page). It uses `kcContext.oauth.code`,
`oauth.clientScopesRequested[].consentScreenText`, `client.name/clientId`, `url.oauthAction`
and two submit buttons named `accept` and `cancel`.

## Multi-account

Consent belongs to a Keycloak user. With several accounts in one browser, each account the
user picks for a service is asked once for that service; the answers are independent.
