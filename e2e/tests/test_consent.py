"""Area: consent. A service created by hand in the admin console asks the user before it gets their data.

Clients here are created through the admin API the way a person does it in the console: without
`consentRequired`. The chart's client policy (scoutid-config/06-client-policies.yaml) must switch it on
at creation, and only then: afterwards the client's switch is the only setting.
"""
import json
import os
import subprocess
import sys
import unittest
import urllib.error
import urllib.parse
import urllib.request

from .lib import (A, B, CONSENT, D, KC, REALM, REDIRECT, SERVICE, Browser, CONSENT_PAGE, account, kc_admin,
                  kc_user, log_in, reset_world)

HUMAN = "e2e-human-client"
FIRST_PARTY, OLD = "e2e-first-party", "e2e-old-client"
USER_A, USER_B, USER_D = (f"{who[1]}@scoutnet" for who in (A, B, D))
# realm-management is last: the admin API refuses to save it
BUILTINS = ["account", "account-console", "security-admin-console", "admin-cli", "broker", "realm-management"]
SCOPE = "openid profile email phone"


def new_client(client_id, **fields):
    """A client as the console creates it: only what the form asks for, no consentRequired."""
    rep = {"clientId": client_id, "protocol": "openid-connect", "enabled": True, **fields}
    kc_admin("clients", "POST", rep)
    return client_by_id(client_id)


def client_by_id(client_id):
    found = kc_admin(f"clients?clientId={urllib.parse.quote(client_id)}")
    return found[0] if found else None


def delete_client(client_id):
    c = client_by_id(client_id)
    if c:
        kc_admin(f"clients/{c['id']}", "DELETE")


def human_client(client_id=HUMAN):
    return new_client(client_id, publicClient=True, standardFlowEnabled=True, directAccessGrantsEnabled=False,
                      redirectUris=[REDIRECT], attributes={"pkce.code.challenge.method": "S256"})


def save(client_id, **changes):
    """Save the client's settings form in the console."""
    c = client_by_id(client_id)
    kc_admin(f"clients/{c['id']}", "PUT", {**c, **changes})
    return client_by_id(client_id)


def login(client, who, consent=None):
    """Log in and stop at whatever comes first; `consent` is how the browser answers a consent page."""
    b = Browser(client)
    b.consent = consent
    return b, b.login(who, scope=SCOPE)


class Consent(unittest.TestCase):
    def client(self, client_id):
        """A public client created as in the console, deleted after the test."""
        delete_client(client_id)
        self.addCleanup(delete_client, client_id)
        return human_client(client_id)

    def assert_consent_page(self, kind, page):
        self.assertEqual((kind, getattr(page, "id", page)), ("page", CONSENT_PAGE))

    def grant(self, b, page):
        return b.follow(b.action_url(page), data={"code": page.kc["oauth"]["code"], "accept": "x"})

    def test_a_service_created_by_hand_asks_each_account_once(self):
        """A service added in the admin console asks each user once before it gets their data, and again if they
        take the consent back."""
        reset_world(USER_A, USER_B, USER_D)
        self.assertTrue(self.client(HUMAN)["consentRequired"])
        b, (kind, page) = login(HUMAN, A)
        self.assert_consent_page(kind, page)
        self.assertEqual(page.kc["client"]["clientId"], HUMAN)
        self.assertTrue(page.kc["oauth"]["code"])
        # roles (Keycloak's own roles, not Scoutnet's) is requested but not shown
        shown = {s["consentScreenText"] for s in page.kc["oauth"]["clientScopesRequested"]}
        self.assertEqual(shown, {"${scoutidConsentProfile}", "${scoutidConsentEmail}", "${scoutidConsentPhone}"})
        for lang in ("sv", "en"):
            texts = kc_admin(f"localization/{lang}")
            for key in ("Profile", "Email", "Phone", "Memberships", "Offline"):
                self.assertTrue(texts.get(f"scoutidConsent{key}"), (lang, key))
            self.assertNotIn("scoutidConsentRoles", texts)
        kind, params = self.grant(b, page)
        self.assertEqual(kind, "callback")
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], A[1])
        kind, params = login(HUMAN, A)[1]
        self.assertEqual(kind, "callback", "consent was asked a second time")
        self.assertIn("code", params)
        self.assert_consent_page(*login(HUMAN, D)[1])
        kc_admin(f"users/{kc_user(USER_A)['id']}/consents/{HUMAN}", "DELETE")
        self.assert_consent_page(*login(HUMAN, A)[1])

        # several accounts in one browser: each is asked for itself, and the page says who consents
        b = Browser(CONSENT)
        b.consent = None
        kind, page = log_in(b, A, CONSENT)
        self.assert_consent_page(kind, page)
        self.assertEqual(page.kc["scoutidAccount"], {"displayName": "Förälder A", "memberNo": A[1]})
        self.assertEqual(self.grant(b, page)[0], "callback")
        self.assertEqual(b.authorize(prompt="none")[0], "callback", "same account again: no consent")
        kind, page = log_in(b, B, CONSENT, prompt="select_account")
        self.assert_consent_page(kind, page)
        self.assertEqual(page.kc["scoutidAccount"], {"displayName": "Förälder B", "memberNo": B[1]})
        kind, params = self.grant(b, page)
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", B[1]))
        _, page = b.authorize(prompt="select_account")
        kind, _ = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual(kind, "callback", "first account chosen again: consent already given")

    def test_declining_gives_access_denied_and_leaves_nothing(self):
        """Saying no gives the service nothing: no code, no remembered consent, no usable account."""
        reset_world(USER_A, USER_D)
        self.client(HUMAN)
        for _ in range(2):  # declining leaves no consent behind, so the second try asks again
            b, (kind, page) = login(HUMAN, D)
            self.assert_consent_page(kind, page)
            kind, params = b.follow(b.action_url(page), data={"code": page.kc["oauth"]["code"], "cancel": "x"})
            self.assertEqual((kind, params.get("error")), ("callback", "access_denied"))
            self.assertNotIn("code", params)

        b = Browser(CONSENT)
        b.consent = "cancel"
        kind, params = log_in(b, A, CONSENT)
        self.assertEqual((kind, params.get("error")), ("callback", "access_denied"))
        for client in (CONSENT, SERVICE):  # SERVICE has its consent accepted, and still needs the password
            b.client = client
            kind, params = b.authorize(prompt="none")
            self.assertEqual((kind, params.get("error")), ("callback", "login_required"), client)
            kind, page = b.authorize()
            self.assertEqual(kind, "page", client)
            if page.id == "account-chooser.ftl":
                self.assertTrue(account(page, A)["expired"])
            else:
                self.assertEqual(page.id, "login.ftl")

    def test_an_admin_switches_consent_off_and_on_again(self):
        """An admin may switch consent off for a first party service; the choice stays until it is changed."""
        reset_world(USER_A)
        self.client(FIRST_PARTY)
        self.assertFalse(save(FIRST_PARTY, consentRequired=False)["consentRequired"])
        self.assertFalse(save(FIRST_PARTY, name="renamed")["consentRequired"], "a later save switched it on")
        kind, params = login(FIRST_PARTY, A)[1]
        self.assertEqual(kind, "callback", "asked for consent although it is switched off")
        self.assertIn("code", params)
        self.assertTrue(save(FIRST_PARTY, consentRequired=True)["consentRequired"])
        self.assert_consent_page(*login(FIRST_PARTY, A)[1])

    def test_which_clients_the_policy_covers(self):
        """Every new client asks for consent, however it is created; Keycloak's own clients never do."""
        for client_id in ("e2e-machine-client", "e2e-console-off"):
            delete_client(client_id)
            self.addCleanup(delete_client, client_id)
        with self.subTest("created with consent off"):
            c = new_client("e2e-console-off", publicClient=True, standardFlowEnabled=True, consentRequired=False)
            self.assertTrue(c["consentRequired"])
        for client_id in BUILTINS[:-1]:
            with self.subTest("built-in, saved unchanged", client=client_id):
                c = client_by_id(client_id)
                self.assertFalse(c["consentRequired"])
                kc_admin(f"clients/{c['id']}", "PUT", c)
                self.assertFalse(client_by_id(client_id)["consentRequired"])
        with self.subTest("realm-management"):
            self.assertFalse(client_by_id("realm-management")["consentRequired"])
        with self.subTest("the config job never creates a built-in"):
            # The policy acts on creation: keycloak-config-cli must only ever update the built-ins.
            builtins = {client_by_id(c)["id"] for c in BUILTINS}
            events = kc_admin("admin-events?resourceTypes=CLIENT&operationTypes=CREATE&max=1000")
            created = {e["resourcePath"].split("/")[1] for e in events}
            self.assertTrue(created, "no client creation was recorded")
            self.assertFalse(builtins & created)
        with self.subTest("dynamic registration"):
            body = json.dumps({"client_name": "e2e-dynamic-client", "redirect_uris": [REDIRECT]}).encode()
            url = f"{KC}/realms/{REALM}/clients-registrations/openid-connect"

            def register(token=None):
                headers = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})}
                return urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers))

            with self.assertRaises(urllib.error.HTTPError) as anonymous:  # Keycloak's Trusted Hosts policy
                register()
            self.assertEqual(anonymous.exception.code, 403)
            token = kc_admin("clients-initial-access", "POST", {"count": 1, "expiration": 60})["token"]
            with register(token) as r:
                client_id = json.load(r)["client_id"]
            self.assertTrue(client_by_id(client_id)["consentRequired"])
            delete_client(client_id)
        with self.subTest("service account"):
            c = new_client("e2e-machine-client", publicClient=False, standardFlowEnabled=False,
                           serviceAccountsEnabled=True, clientAuthenticatorType="client-secret")
            self.assertTrue(c["consentRequired"])  # harmless: consent is a browser step
            secret = kc_admin(f"clients/{c['id']}/client-secret")["value"]
            req = urllib.request.Request(f"{KC}/realms/{REALM}/protocol/openid-connect/token", data=urllib.parse.urlencode(
                dict(grant_type="client_credentials", client_id="e2e-machine-client", client_secret=secret)).encode())
            with urllib.request.urlopen(req) as r:
                self.assertIn("access_token", json.load(r))

    def test_the_audit_script_lists_clients_that_do_not_ask(self):
        """scripts/consent-audit.py of the chart: the overview of the clients that do not ask."""
        script = os.path.join(os.environ.get("SCOUTID_HELM_DIR", ""), "scripts", "consent-audit.py")
        if not os.path.exists(script):
            self.skipTest("set SCOUTID_HELM_DIR to a chart checkout with scripts/consent-audit.py")
        self.addCleanup(kc_admin, "client-policies/policies", "PUT", kc_admin("client-policies/policies"))
        self.client(OLD)

        def listed():
            r = subprocess.run([sys.executable, "-I", script, "--url", KC], capture_output=True, text=True,
                               env={"KC_ADMIN_PASSWORD": "admin", "PATH": os.environ["PATH"]})
            self.assertEqual(r.returncode, 0, r.stderr)
            return [line.strip() for line in r.stdout.splitlines()[1:]]

        self.assertNotIn(OLD, listed())
        save(OLD, consentRequired=False)
        self.assertIn(OLD, listed())
        self.assertFalse(client_by_id(OLD)["consentRequired"], "the audit must not change anything")

        delete_client(OLD)
        kc_admin("client-policies/policies", "PUT", {"policies": []})  # the realm as it was before the upgrade
        human_client(OLD)
        clients = listed()
        self.assertIn(OLD, clients)
        self.assertFalse(set(BUILTINS) & set(clients))
