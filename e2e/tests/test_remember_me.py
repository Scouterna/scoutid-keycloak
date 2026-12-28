"""Area: remember-me and cookie re-authentication.

Remember-me makes the provider ask Scoutnet for a persistent token and store it. A later
login with the SSO cookie re-fetches the profile from Scoutnet (throttled by the flow's
fetch interval, 60 minutes in the chart) using that token. The tests make the fetch due by
moving the user's `scoutnet_last_fetch` attribute two hours back through the admin API (not further:
data older than a day is refused while Scoutnet is down).
"""
import time, unittest

from .lib import A, Browser, kc_user, mock, reset_world, set_user_attribute


def persistent_tokens(key="forelder-a"):
    return next(p for p in mock("state")["people"] if p["key"] == key)["persistentTokens"]


def make_fetch_due():
    set_user_attribute(kc_user(f"{A[1]}@scoutnet"), "scoutnet_last_fetch", str(int((time.time() - 2 * 3600) * 1000)))


class RememberMe(unittest.TestCase):
    def setUp(self):
        reset_world(f"{A[1]}@scoutnet")

    def test_remember_me_stores_a_persistent_token(self):
        Browser().login_tokens(A, remember=True)
        self.assertEqual(persistent_tokens(), 1)

    def test_without_remember_me_no_persistent_token(self):
        Browser().login_tokens(A, remember=False)
        self.assertEqual(persistent_tokens(), 0)

    def test_scoutnet_is_told_which_deployment_asks(self):
        """SCOUTID_DEPLOYMENT_NAME (compose.yaml): another app id than production's, so neither replaces the other."""
        Browser().login_tokens(A, remember=True)
        Browser().login_tokens(A, remember=False)
        self.assertEqual([(login["appId"], login["appName"]) for login in mock("state")["logins"]],
                         [("scoutid-keycloak-e2e-scoutid", "ScoutID (e2e)"), (None, "ScoutID (e2e)")])

    def test_cookie_reauth_within_interval_does_not_ask_scoutnet(self):
        b = Browser()
        b.login_tokens(A, remember=True)
        fetches = mock("state")["profileFetches"]
        kind, params = b.authorize(login_hint=A[1])
        self.assertEqual(kind, "callback", "SSO cookie logs in without a password")
        self.assertEqual(mock("state")["profileFetches"], fetches)
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], A[1])

    def test_cookie_reauth_refreshes_profile_from_scoutnet(self):
        b = Browser()
        before = b.login_tokens(A, remember=True)
        self.assertEqual(before["id"]["given_name"], "Förälder")
        mock("rename/forelder-a", {"first": "Nyttnamn", "last": "Ändrat"})
        make_fetch_due()
        fetches = mock("state")["profileFetches"]
        kind, params = b.authorize(login_hint=A[1])
        self.assertEqual(kind, "callback")
        after = b.tokens(params)
        self.assertEqual(mock("state")["profileFetches"], fetches + 1)
        self.assertEqual((after["id"]["given_name"], after["id"]["family_name"]), ("Nyttnamn", "Ändrat"))
        self.assertEqual(after["id"]["sub"], before["id"]["sub"])

    def test_revoked_token_falls_back_to_the_password_form(self):
        b = Browser()
        b.login_tokens(A, remember=True)
        mock("revoke-tokens/forelder-a")
        make_fetch_due()
        kind, page = b.authorize(login_hint=A[1])
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        # and the password form still works
        kind, params = b.submit(page, {"username": A[1], "password": A[3]})
        self.assertEqual(kind, "callback")

    def test_without_stored_token_a_due_fetch_asks_for_the_password(self):
        b = Browser()
        b.login_tokens(A, remember=False)
        make_fetch_due()
        kind, page = b.authorize(login_hint=A[1])
        self.assertEqual((kind, page.id), ("page", "login.ftl"))

    def test_scoutnet_outage_keeps_the_stored_data(self):
        b = Browser()
        b.login_tokens(A, remember=True)
        make_fetch_due()
        mock("rename/forelder-a", {"first": "Nyttnamn", "last": "Ändrat"})
        mock("outage", {"enabled": True})
        try:
            kind, params = b.authorize(login_hint=A[1])
            self.assertEqual(kind, "callback", "no password while Scoutnet is down")
            self.assertEqual(b.tokens(params)["id"]["given_name"], "Förälder")
        finally:
            mock("outage", {"enabled": False})
