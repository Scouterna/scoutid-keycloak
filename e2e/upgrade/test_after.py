"""Upgrade test, step 2: on the candidate image and the same database, the state is intact."""
import json, unittest

from tests.lib import A, D, OIDC, Browser, kc_admin, kc_user, mock, set_user_attribute, stored_tokens

from .common import BANKID_USER, browser_with, load, realm_export, save, snapshot


def setUpModule():
    global state
    state = load()
    save(realm_export=realm_export())   # compared by step 3, after the realm config ran again


def hinted(browser, who):
    """A login naming `who`. A session from before the upgrade belongs to no service yet, so the chooser offers it."""
    kind, page = browser.authorize(login_hint=who[1])
    if kind == "page" and page.id == "account-chooser.ftl":
        return browser.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]})
    return kind, page


class Survives(unittest.TestCase):
    def test_member_user_credentials_and_attributes(self):
        self.assertEqual(snapshot(f"{A[1]}@scoutnet"), state["member"])

    def test_bankid_person_user_and_its_link(self):
        self.assertEqual(snapshot(BANKID_USER), state["person"])

    def test_refresh_token_still_works(self):
        """Keycloak 26 persists user sessions in the database, so a refresh token outlives the restart."""
        status, _, body = Browser().request(f"{OIDC}/token", data=dict(
            grant_type="refresh_token", refresh_token=state["refresh_token"], client_id="e2e-client"))
        self.assertEqual(status, 200, body)

    def test_sso_session_and_stored_scoutnet_token_still_work(self):
        browser = browser_with(state["cookies"])
        kind, params = hinted(browser, A)
        self.assertEqual(kind, "callback", "the SSO cookie needs no password")
        id_token = browser.tokens(params)["id"]
        self.assertEqual(id_token["sub"], state["sub"])
        self.assertEqual(id_token["scoutid_relation"], "self", "an existing client gets the claim too")
        # make the profile fetch due: it must succeed with the token credential stored before the upgrade
        set_user_attribute(kc_user(f"{A[1]}@scoutnet"), "scoutnet_last_fetch", "0")
        fetches = mock("state")["profileFetches"]
        kind, page = hinted(browser, A)
        if kind == "page" and state["token_agent"].startswith("Java-http-client/"):
            # Scoutnet ties a token to its User-Agent. An earlier release sent Java's, so its tokens can be
            # refused once: the password form again, and the token is gone.
            self.assertEqual(page.id, "login.ftl")
            self.assertEqual(stored_tokens(f"{A[1]}@scoutnet"), [])
            return
        self.assertEqual(kind, "callback")
        self.assertEqual(mock("state")["profileFetches"], fetches + 1)
        # a release before token encryption stored it in clear text: reading it encrypted it
        [value] = stored_tokens(f"{A[1]}@scoutnet")
        self.assertTrue(value.startswith("v1."), "the stored token is encrypted")

    def test_a_session_without_remember_me(self):
        """It lasts 60 minutes from now on. A release that did not record when a password login fetched the data
        leaves ScoutID unable to tell its age, and with no stored key the user has to log in again."""
        status, _, body = Browser().request(f"{OIDC}/token", data=dict(
            grant_type="refresh_token", refresh_token=state["short_refresh"], client_id="e2e-client"))
        body = json.loads(body)
        if state["fetch_time_recorded"]:
            self.assertEqual(status, 200, body)
            self.assertLessEqual(body["refresh_expires_in"], 3600)
        else:
            self.assertEqual((status, body.get("error")), (400, "invalid_grant"), body)
            kind, page = hinted(browser_with(state["short_cookies"]), D)
            self.assertEqual((kind, page.id), ("page", "login.ftl"))

    def test_an_existing_client_keeps_its_consent_setting(self):
        """Consent by default applies when a client is created; one from before the upgrade is left alone."""
        self.assertFalse(kc_admin("clients?clientId=e2e-client")[0]["consentRequired"])

    def test_the_new_login_flow_has_replaced_the_old_one(self):
        self.assertEqual(kc_admin("")["browserFlow"], "ScoutID login")
        self.assertNotIn("ScoutID browser login", [f["alias"] for f in kc_admin("authentication/flows")])

    def test_password_login_finds_the_same_user(self):
        self.assertEqual(Browser().login_tokens(A)["id"]["sub"], state["sub"])
