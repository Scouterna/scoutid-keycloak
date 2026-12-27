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

from .lib import A, D, KC, REDIRECT, REALM, Browser, CONSENT_PAGE, kc_admin, kc_user, reset_world

HUMAN = "e2e-human-client"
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


class Consent(unittest.TestCase):
    """Every test starts from a clean world (no users, so no stored consents) and stands on its own."""

    @classmethod
    def setUpClass(cls):
        delete_client(HUMAN)
        cls.client = human_client()

    @classmethod
    def tearDownClass(cls):
        delete_client(HUMAN)

    def setUp(self):
        reset_world(f"{A[1]}@scoutnet", f"{D[1]}@scoutnet")

    def login(self, who, consent=None):
        """Log in and stop at whatever comes first; `consent` is how the browser answers a consent page."""
        b = Browser(HUMAN)
        b.consent = consent
        return b, b.login(who, scope=SCOPE)

    def accept(self, who):
        b, (kind, page) = self.login(who)
        self.assertEqual(page.id, CONSENT_PAGE)
        return b, b.follow(b.action_url(page), data={"code": page.kc["oauth"]["code"], "accept": "x"})

    def test_a_client_created_without_the_switch_requires_consent(self):
        self.assertTrue(self.client["consentRequired"])

    def test_first_login_shows_the_consent_page_for_the_client(self):
        _, (kind, page) = self.login(A)
        self.assertEqual((kind, page.id), ("page", CONSENT_PAGE))
        self.assertEqual(page.kc["client"]["clientId"], HUMAN)
        self.assertTrue(page.kc["oauth"]["code"])

    def test_consent_lists_what_is_shared_in_swedish_and_english(self):
        _, (_, page) = self.login(A)
        # roles (Keycloak's own roles, not Scoutnet's) is requested but not shown
        shown = {s["consentScreenText"] for s in page.kc["oauth"]["clientScopesRequested"]}
        self.assertEqual(shown, {"${scoutidConsentProfile}", "${scoutidConsentEmail}", "${scoutidConsentPhone}"})
        for lang, profile in (("sv", "Ditt namn"), ("en", "Your name")):
            texts = kc_admin(f"localization/{lang}")
            for key in ("Profile", "Email", "Phone", "Memberships", "Offline"):
                self.assertTrue(texts.get(f"scoutidConsent{key}"), (lang, key))
            self.assertNotIn("scoutidConsentRoles", texts)
            self.assertTrue(texts["scoutidConsentProfile"].startswith(profile))

    def test_accepting_continues_to_the_client(self):
        b, (kind, params) = self.accept(A)
        self.assertEqual(kind, "callback")
        self.assertIn("code", params)
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], "9100001")

    def test_the_second_login_does_not_ask_again(self):
        self.accept(A)
        kind, params = self.login(A)[1]
        self.assertEqual(kind, "callback", "consent was asked a second time")
        self.assertIn("code", params)

    def test_a_different_user_is_asked(self):
        self.accept(A)
        kind, page = self.login(D)[1]
        self.assertEqual((kind, page.id), ("page", CONSENT_PAGE))

    def test_declining_returns_access_denied_and_is_not_remembered(self):
        for _ in range(2):  # declining leaves no consent behind, so the second try asks again
            b, (kind, page) = self.login(D)
            self.assertEqual(page.id, CONSENT_PAGE)
            kind, params = b.follow(b.action_url(page), data={"code": page.kc["oauth"]["code"], "cancel": "x"})
            self.assertEqual(kind, "callback")
            self.assertEqual(params.get("error"), "access_denied")
            self.assertNotIn("code", params)

    def test_revoking_the_consent_asks_again(self):
        self.accept(A)
        user = kc_user(f"{A[1]}@scoutnet")
        kc_admin(f"users/{user['id']}/consents/{HUMAN}", "DELETE")
        kind, page = self.login(A)[1]
        self.assertEqual((kind, page.id), ("page", CONSENT_PAGE))


def save(client_id, **changes):
    """Save the client's settings form in the console."""
    c = client_by_id(client_id)
    kc_admin(f"clients/{c['id']}", "PUT", {**c, **changes})
    return client_by_id(client_id)


class Switch(unittest.TestCase):
    """An admin may switch consent off for a service; the choice stays until it is changed."""

    CLIENT = "e2e-first-party"

    def setUp(self):
        reset_world(f"{A[1]}@scoutnet")
        delete_client(self.CLIENT)
        human_client(self.CLIENT)

    def tearDown(self):
        delete_client(self.CLIENT)

    def login(self):
        b = Browser(self.CLIENT)
        b.consent = None
        return b.login(A, scope=SCOPE)

    def test_switched_off_it_stays_off_and_nobody_is_asked(self):
        self.assertFalse(save(self.CLIENT, consentRequired=False)["consentRequired"])
        self.assertFalse(save(self.CLIENT, name="renamed")["consentRequired"], "a later save switched it on")
        kind, params = self.login()
        self.assertEqual(kind, "callback", "asked for consent although it is switched off")
        self.assertIn("code", params)

    def test_switched_on_again_it_asks_again(self):
        save(self.CLIENT, consentRequired=False)
        self.assertTrue(save(self.CLIENT, consentRequired=True)["consentRequired"])
        kind, page = self.login()
        self.assertEqual((kind, page.id), ("page", CONSENT_PAGE))


class Policy(unittest.TestCase):
    """Which clients the client policy switches consent on for."""

    def tearDown(self):
        for c in ("e2e-machine-client", "e2e-console-off"):
            delete_client(c)

    def test_a_client_cannot_be_created_with_consent_off(self):
        c = new_client("e2e-console-off", publicClient=True, standardFlowEnabled=True, consentRequired=False)
        self.assertTrue(c["consentRequired"])

    def test_builtin_clients_do_not_ask_and_stay_that_way_when_saved(self):
        for client_id in BUILTINS[:-1]:
            c = client_by_id(client_id)
            with self.subTest(client=client_id):
                self.assertFalse(c["consentRequired"])
                kc_admin(f"clients/{c['id']}", "PUT", c)  # saved in the console without changes
                self.assertFalse(client_by_id(client_id)["consentRequired"])

    def test_the_config_job_never_creates_a_builtin_client(self):
        # The policy acts on creation: keycloak-config-cli must only ever update the built-ins.
        builtins = {client_by_id(c)["id"] for c in BUILTINS}
        events = kc_admin("admin-events?resourceTypes=CLIENT&operationTypes=CREATE&max=1000")
        created = {e["resourcePath"].split("/")[1] for e in events}
        self.assertTrue(created, "no client creation was recorded")
        self.assertFalse(builtins & created)

    def test_realm_management_does_not_ask(self):
        self.assertFalse(client_by_id("realm-management")["consentRequired"])

    def test_dynamic_registration_is_not_open_and_a_registered_client_requires_consent(self):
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

    def test_a_service_account_client_still_gets_tokens(self):
        c = new_client("e2e-machine-client", publicClient=False, standardFlowEnabled=False,
                       serviceAccountsEnabled=True, clientAuthenticatorType="client-secret")
        self.assertTrue(c["consentRequired"])  # harmless: consent is a browser step
        secret = kc_admin(f"clients/{c['id']}/client-secret")["value"]
        req = urllib.request.Request(f"{KC}/realms/{REALM}/protocol/openid-connect/token", data=urllib.parse.urlencode(
            dict(grant_type="client_credentials", client_id="e2e-machine-client", client_secret=secret)).encode())
        with urllib.request.urlopen(req) as r:
            self.assertIn("access_token", json.load(r))


class Audit(unittest.TestCase):
    """scripts/consent-audit.py: the overview of the clients that do not ask."""

    HELM = os.environ.get("SCOUTID_HELM_DIR", "")

    def setUp(self):
        script = os.path.join(self.HELM, "scripts", "consent-audit.py")
        if not os.path.exists(script):
            self.skipTest("set SCOUTID_HELM_DIR to a chart checkout with scripts/consent-audit.py")
        self.script = script
        self.policies = kc_admin("client-policies/policies")
        delete_client("e2e-old-client")

    def tearDown(self):
        kc_admin("client-policies/policies", "PUT", self.policies)
        delete_client("e2e-old-client")

    def listed(self):
        r = subprocess.run([sys.executable, "-I", self.script, "--url", KC], capture_output=True, text=True,
                           env={"KC_ADMIN_PASSWORD": "admin", "PATH": os.environ["PATH"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        return [line.strip() for line in r.stdout.splitlines()[1:]]

    def test_lists_a_client_only_while_its_switch_is_off(self):
        human_client("e2e-old-client")
        self.assertNotIn("e2e-old-client", self.listed())
        save("e2e-old-client", consentRequired=False)
        self.assertIn("e2e-old-client", self.listed())
        self.assertFalse(client_by_id("e2e-old-client")["consentRequired"], "the audit must not change anything")

    def test_lists_a_client_created_before_the_policy_and_no_builtin(self):
        kc_admin("client-policies/policies", "PUT", {"policies": []})  # the realm as it was before the upgrade
        human_client("e2e-old-client")
        listed = self.listed()
        self.assertIn("e2e-old-client", listed)
        self.assertFalse(set(BUILTINS) & set(listed))
