"""Upgrade test, step 1: on the previous release, create state through the real flows."""
import unittest

from tests.lib import A, Browser

from .common import BANKID_USER, dump_cookies, login_with_bankid, save, snapshot


class CreateState(unittest.TestCase):
    def test_create_state(self):
        browser = Browser()
        tokens = browser.login_tokens(A, remember=True)
        member = snapshot(f"{A[1]}@scoutnet")
        self.assertIn("scoutnet-token", [c[1] for c in member["credentials"]], "remember-me stored a token")

        login_with_bankid(Browser())
        person = snapshot(BANKID_USER)
        self.assertEqual(person["federated"], ["bankid"])

        save(member=member, person=person, sub=tokens["id"]["sub"],
             refresh_token=tokens["refresh_token"], cookies=dump_cookies(browser))
