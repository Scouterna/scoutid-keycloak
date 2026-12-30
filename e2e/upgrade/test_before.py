"""Upgrade test, step 1: on the previous release, create state through the real flows."""
import unittest

from tests.lib import A, D, Browser, mock

from .common import BANKID_USER, dump_cookies, login_with_bankid, save, snapshot


class CreateState(unittest.TestCase):
    def test_create_state(self):
        browser = Browser()
        tokens = browser.login_tokens(A, remember=True)
        member = snapshot(f"{A[1]}@scoutnet")
        self.assertIn("scoutnet-token", [c[1] for c in member["credentials"]], "remember-me stored a token")
        [token_agent] = next(p["userAgents"] for p in mock("state")["people"] if p["memberNo"] == int(A[1]))

        login_with_bankid(Browser())
        person = snapshot(BANKID_USER)
        self.assertEqual(person["federated"], ["bankid"])

        # someone without "remember me": no Scoutnet key is stored for them
        short = Browser()
        short_refresh = short.login_tokens(D)["refresh_token"]
        fetch_time_recorded = "scoutnet_last_fetch" in snapshot(f"{D[1]}@scoutnet")["attributes"]

        save(token_agent=token_agent, short_refresh=short_refresh, short_cookies=dump_cookies(short), fetch_time_recorded=fetch_time_recorded,
             member=member, person=person, sub=tokens["id"]["sub"],
             refresh_token=tokens["refresh_token"], cookies=dump_cookies(browser))
