"""Area: login. Password login through the real browser flow, against the mock Scoutnet."""
import unittest

from .lib import A, Browser, mock, reset_world

FORELDER_C = ("forelder-c", "9100003", "190001030003", "losenC")  # exists, but is not a member


class PasswordLogin(unittest.TestCase):
    def setUp(self):
        reset_world(f"{A[1]}@scoutnet")

    def test_username_forms_log_in_the_same_user(self):
        """Member number, personnummer (12 digits, with dash) and email all work.
        (10-digit personnummer are not tested: the provider reads them as born 19xx/20xx within the
        last 100 years, and the fixture people are born 1900.)"""
        subs = set()
        for username in (A[1], A[2], "19000101-0001", "forelder.a@example.test"):
            with self.subTest(username=username):
                t = Browser().login_tokens(A, username=username)
                self.assertEqual(t["id"]["preferred_username"], f"{A[1]}@scoutnet")
                subs.add(t["id"]["sub"])
        self.assertEqual(len(subs), 1, "same Keycloak user for every username form")

    def test_wrong_password_is_refused(self):
        kind, page = Browser().login(A, password="fel-losenord")
        self.assertEqual(kind, "page")
        self.assertEqual(page.id, "login.ftl")
        self.assertTrue(page.error, "an error message is shown")

    def test_unknown_user_is_refused(self):
        kind, page = Browser().login(A, username="9999999")
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertTrue(page.error)

    def test_non_member_is_refused(self):
        kind, page = Browser().login(FORELDER_C)
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertTrue(page.error)

    def test_scoutnet_outage_refuses_login(self):
        mock("outage", {"enabled": True})
        try:
            kind, page = Browser().login(A)
            self.assertEqual((kind, page.id), ("page", "login.ftl"))
            self.assertTrue(page.error)
        finally:
            mock("outage", {"enabled": False})

    def test_login_page_offers_remember_me_and_no_registration(self):
        _, page = Browser().authorize()
        self.assertTrue(page.kc.get("realm", {}).get("rememberMe"))
        self.assertFalse(page.kc.get("realm", {}).get("registrationAllowed"))
        self.assertFalse(page.kc.get("realm", {}).get("resetPasswordAllowed"))
