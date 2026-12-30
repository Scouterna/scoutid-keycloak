"""Behaviour of Keycloak 26.8.4 that ScoutID relies on. Each test names the Keycloak behaviour, the
ScoutID code that depends on it and what to re-evaluate when it fails after an upgrade."""
import json, time, unittest

from .lib import (A, B, BARE, BARE_SCOPE, KC, OTHER, SERVICE, Browser, account, end_sessions, kc_admin, live_sessions,
                  log_in, password, reset_world, sql)
from .test_consent import BUILTINS, client_by_id, delete_client, new_client, save
from .test_saml import SAML, answer, choose, saml


class Quirks(unittest.TestCase):
    def setUp(self):
        reset_world(f"{A[1]}@scoutnet", f"{B[1]}@scoutnet")

    def two_accounts(self):
        """A, then B, at SERVICE: SERVICE is bound to B, OTHER to nothing."""
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        return b

    def choose_at_other(self, b, who):
        b.client = OTHER
        _, page = b.authorize()
        b.submit(page, {"selectedAccount": account(page, who)["key"]})

    def test_quirk_a_login_does_not_end_the_other_accounts_session(self):
        """Keycloak: AuthenticationManager deletes the session named by KEYCLOAK_IDENTITY after every login.
        ScoutID: ScoutidCookieProvider hides that cookie from it (design decision D30, docs/multi-account.md).
        If this fails, the first account's session disappears: re-evaluate the workaround."""
        b = Browser()
        log_in(b, A, SERVICE)
        self.assertEqual(live_sessions(A), 1)
        log_in(b, B, SERVICE, prompt="select_account")
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1), "adding B must not end A's session")
        self.choose_at_other(b, A)   # choosing A again for another client does not end B's either
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))

    def test_quirk_the_device_cookie_has_keycloaks_same_site(self):
        """Keycloak: its identity cookie is SameSite=None; Secure in a secure context (https and http://localhost).
        ScoutID: DeviceCookieStore does the same, so silent cross-site requests carry both.
        If this fails, re-evaluate which attributes the device cookie should follow."""
        b = Browser()
        log_in(b, A, SERVICE)
        device = next(c for c in b.jar if c.name == "SCOUTID_DEVICE")
        identity = next(c for c in b.jar if c.name == "KEYCLOAK_IDENTITY")
        self.assertEqual(device.get_nonstandard_attr("SameSite"), "None")
        self.assertEqual(identity.get_nonstandard_attr("SameSite"), "None")
        self.assertTrue(device.secure)
        self.assertTrue(device.has_nonstandard_attr("HttpOnly"))

    def test_quirk_one_set_cookie_per_response(self):
        """Keycloak: keeps only one cookie of a name in a response, and a request may write it several times.
        ScoutID: DeviceCookieStore writes SCOUTID_DEVICE once per response.
        If this fails, check which of the values the browser keeps."""
        b = self.two_accounts()
        self.choose_at_other(b, A)
        _, page = b.authorize(prompt="select_account")
        b.submit(page, {"action": "remove", "selectedAccount": account(page, A)["key"]})
        device = [[c for c in headers if c.startswith("SCOUTID_DEVICE=")] for headers in b.set_cookies]
        self.assertTrue(any(device), "the cookie was written")
        self.assertTrue(all(len(c) <= 1 for c in device), device)

    def test_quirk_the_access_token_needs_sub_without_the_basic_scope(self):
        """Keycloak: since 26 `sub` is added to the access token by the `basic` client scope.
        ScoutID: the chart's profile scope has a sub mapper, for clients without `basic`.
        If this fails, check where `sub` comes from now."""
        t = Browser(BARE).login_tokens(A, **BARE_SCOPE)
        self.assertEqual(t["at"].get("sub"), t["id"]["sub"])

    def test_quirk_client_policies_see_creation_but_not_saves(self):
        """Keycloak: a client policy with the client-updater-context condition can act on creation alone.
        ScoutID: chart scoutid-config/06-client-policies.yaml switches consent on at creation; afterwards the
        client's switch is the only setting. If this fails, an admin's choice is overridden or new clients do not
        ask: re-evaluate the policy."""
        client = "e2e-quirk-client"
        delete_client(client)
        self.addCleanup(delete_client, client)
        created = new_client(client, publicClient=True, standardFlowEnabled=True, consentRequired=False)
        self.assertTrue(created["consentRequired"], "created: switched on")
        self.assertFalse(save(client, consentRequired=False)["consentRequired"], "saved: stays off")
        self.assertFalse(save(client, name="renamed")["consentRequired"], "saved again: stays off")
        self.assertFalse(save(BUILTINS[0])["consentRequired"], "a built-in saved unchanged stays off")
        events = kc_admin("admin-events?resourceTypes=CLIENT&operationTypes=CREATE&max=1000")
        self.assertNotIn(client_by_id(BUILTINS[0])["id"], {e["resourcePath"].split("/")[1] for e in events})

    def test_quirk_saml_is_passive_is_not_passed_on(self):
        """Keycloak: runs a SAML IsPassive request through the authenticators without saying that it is passive (no
        client note, unlike ForceAuthn). ScoutID: SamlRequests reads it from the request itself. If this fails, Keycloak
        may now mark such requests: use its mark instead. (Seen through the client notes, which a login leaves on its
        session; an authentication note or an API would not show here.)"""

        def notes(**request):
            """The client notes of a new SAML session, made by this request in a browser where A is logged in."""
            end_sessions(A)
            b = Browser()
            log_in(b, A, SERVICE)
            kind, value = saml(b, **request)
            if kind == "page" and value.id == "account-chooser.ftl":
                kind, value = choose(b, value, A)
            elif kind == "page":
                kind, value = answer(*password(b, value, A))
            self.assertEqual((kind, value[0]), ("saml", ["Success"]), request)
            [row] = sql(f"SELECT data FROM offline_client_session WHERE client_id = '{client_by_id(SAML)['id']}'")
            return set(json.loads(row)["notes"])

        log_in(Browser(), A, SERVICE)   # creates the user, whose sessions notes() ends first
        interactive = notes()   # the first one: it also gives the consent a passive login needs
        self.assertEqual(notes(passive=True), interactive)
        self.assertTrue(notes(force=True) - interactive, "ForceAuthn is passed on, and a mark for IsPassive would show too")

    def test_quirk_an_authenticator_can_answer_prompt_none_with_its_own_error(self):
        """Keycloak: an authenticator's error redirect reaches the client with state and iss and is logged as an
        event. ScoutID: the account chooser answers account_selection_required for prompt=none.
        If this fails, re-evaluate how the chooser ends a silent request."""
        b = self.two_accounts()
        b.client = OTHER
        config = kc_admin("events/config")
        kc_admin("events/config", "PUT", {**config, "eventsEnabled": True, "enabledEventTypes": ["LOGIN_ERROR"]})
        try:
            kind, params = b.authorize(prompt="none")
            self.assertEqual(params.get("error"), "account_selection_required")
            self.assertIn("state", params)
            self.assertEqual(params.get("iss"), f"{KC}/realms/scoutid", "RFC 9207")
            events = kc_admin("events?type=LOGIN_ERROR&client=" + OTHER)
            self.assertIn("account_selection_required", [e.get("error") for e in events])
        finally:
            kc_admin("events/config", "PUT", config)
            kc_admin("events", "DELETE")
