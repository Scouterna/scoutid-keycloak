# ScoutID demo

Try ScoutID by hand: log in with fake accounts, switch between them, see the consent screen and the
tokens a service gets. It runs the same image and realm config as production, against a mock
Scoutnet. **Everything in it is fake; never point it at real systems.**

## Run it

You need Docker (with the compose plugin), bash, curl, and a checkout of
[scoutid-keycloak-helm](https://github.com/Scouterna/scoutid-keycloak-helm) next to this repository
(or set `SCOUTID_HELM_DIR`).

```sh
demo/run.sh up       # about 2-3 minutes the first time
```

Open **http://localhost:8399**. Stop it with `demo/run.sh down`.

On a remote machine, everything listens on localhost only. Open a tunnel with the same port numbers,
because Keycloak redirects to exactly these addresses:

```sh
ssh -L 8380:localhost:8380 -L 8399:localhost:8399 <host>
```

## What's in it

- **http://localhost:8399**: the demo service, with four test services:
  - one exempted from consent, like a first-party service;
  - one that asks for consent;
  - a service with the high security level (data at most 15 minutes old);
  - a service with the low security level (24 hours).

  Each one can log in normally, with "choose account" (`prompt=select_account`), with a forced password
  (`prompt=login`) or silently (`prompt=none`). Once logged in, you see the
  token claims and can refresh the token or log out. The page lists every test account and its password.
  The button **Nollställ demon** at the top wipes all users (with their sessions and consents), the mock
  Scoutnet's changes and the browser's ScoutID cookies; the realm config stays.
- **http://localhost:8380/realms/scoutid/account**: Keycloak's account page, where a user can remove a
  service's access and end sessions.
- **http://localhost:8380/admin**: the admin console (`admin` / `admin`).

## Things to try

- Log in as one account, log out, and use another: the first stays in the list, greyed, with the name only.
- Log in to two services with different accounts, then use "Tyst" (`prompt=none`) on each: the service gets the
  account it used last. A normal login always shows the account chooser, also with one account. A
  `login_hint` skips it only for the account the service used last.
- Accept consent once, then remove the access on the account page: the next token refresh is refused,
  and the next login asks again.

## Trying unreleased code

By default the demo uses the provider and theme jars released in the image. To try a branch, build its
jars and point the demo at them (and at a chart checkout):

```sh
PROVIDER_JAR=/path/to/provider.jar THEME_JAR=/path/to/theme.jar \
SCOUTID_HELM_DIR=/path/to/scoutid-keycloak-helm demo/run.sh up
demo/run.sh reload   # after rebuilding a jar or changing the chart
```

Ports and the compose project can be changed with `KEYCLOAK_PORT` (8380), `SCOUTNET_PORT` (8391),
`DEMO_PORT` (8399) and `COMPOSE_PROJECT_NAME` (`scoutid-demo`). The environment is the e2e dev stack;
see `e2e/README.md` for how it works. The e2e suite's fake e-ID provider is switched off in the demo:
BankID login comes in a later phase.
