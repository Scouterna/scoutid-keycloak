"""Area: session. SSO cookie, logout."""
import unittest

from .lib import A, OIDC, Browser, mock, reset_world


class Session(unittest.TestCase):
    def setUp(self):
        reset_world(f"{A[1]}@scoutnet")

    def test_sso_cookie_with_remember_me_needs_no_password(self):
        b = Browser()
        b.login_tokens(A, remember=True)
        self.assertIn("KEYCLOAK_IDENTITY", b.cookie_names())
        kind, _ = b.authorize(login_hint=A[1])
        self.assertEqual(kind, "callback")

    def test_sso_cookie_without_remember_me_needs_no_password_within_the_window(self):
        """S4: no stored token, but the password login counts as a fetch, so the SSO cookie works for the
        freshness window without asking Scoutnet or for the password."""
        b = Browser()
        b.login_tokens(A)
        self.assertIn("KEYCLOAK_IDENTITY", b.cookie_names())
        fetches = mock("state")["profileFetches"]
        kind, _ = b.authorize(login_hint=A[1])
        self.assertEqual(kind, "callback")
        self.assertEqual(mock("state")["profileFetches"], fetches)

    def test_logout_ends_the_session(self):
        b = Browser()
        t = b.login_tokens(A)
        self.assertEqual(Browser().userinfo(t["access_token"])[0], 200)
        kind, _ = b.logout(t["id_token"])
        self.assertEqual(kind, "callback", "redirected to post_logout_redirect_uri")
        self.assertEqual(Browser().userinfo(t["access_token"])[0], 401)
        kind, page = b.authorize()
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"), "SSO cookie no longer works")
        self.assertTrue(page.kc["accounts"][0]["expired"], "the account stays in the list, signed out")

    def test_refresh_token_is_issued_and_works(self):
        b = Browser()
        t = b.login_tokens(A, remember=True)
        status, _, body = b.request(
            f"{OIDC}/token", data=dict(grant_type="refresh_token", refresh_token=t["refresh_token"], client_id="e2e-client"))
        self.assertEqual(status, 200, body)
