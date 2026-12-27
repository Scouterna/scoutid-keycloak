"""Area: data freshness (docs/sessions-and-freshness.md).

Tokens carry Scoutnet data no older than the client's security level allows: standard 60 minutes,
low 24 hours, high 15 minutes. Data is made old by moving the user's `scoutnet_last_fetch`
back through the admin API; the mock Scoutnet counts the fetches.
"""
import html, json, re, time, unittest, urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .lib import A, KC, OIDC, Browser, kc_admin, kc_user, mock, reset_world, set_user_attribute

USERNAME = f"{A[1]}@scoutnet"
HIGH, LOW = "e2e-high-client", "e2e-low-client"


def age_data(minutes):
    set_user_attribute(kc_user(USERNAME), "scoutnet_last_fetch", str(int((time.time() - minutes * 60) * 1000)))


def fetches():
    return mock("state")["profileFetches"]


def rename(first="Nyttnamn"):
    mock("rename/forelder-a", {"first": first, "last": "Ändrat"})


class Freshness(unittest.TestCase):
    def setUp(self):
        reset_world(USERNAME)

    def login(self, client="e2e-client", remember=True, **kw):
        b = Browser(client)
        if client != "e2e-client":
            b.scope = "openid profile email"   # the class clients have no more scopes than these
        return b, b.login_tokens(A, remember=remember, **kw)

    def refreshed(self, browser, tokens):
        status, t = browser.refresh(tokens)
        self.assertEqual(status, 200, t)
        return t

    def assert_refused(self, browser, tokens):
        status, body = browser.refresh(tokens)
        self.assertEqual((status, body.get("error")), (400, "invalid_grant"), body)

    def assert_fetches_on_refresh(self, browser, tokens, age, expected):
        age_data(age)
        before = fetches()
        t = self.refreshed(browser, tokens)
        self.assertEqual(fetches() - before, expected, f"{browser.client} with data {age} minutes old")
        return t

    def test_refresh_within_the_window_does_not_ask_scoutnet(self):
        b, t = self.login()
        rename()
        t = self.assert_fetches_on_refresh(b, t, age=50, expected=0)
        self.assertEqual(t["id"]["given_name"], "Förälder")

    def test_refresh_of_stale_data_fetches_once_and_returns_new_claims(self):
        b, t = self.login()
        rename()
        after = self.assert_fetches_on_refresh(b, t, age=61, expected=1)
        for token in ("id", "at"):
            self.assertEqual(after[token]["given_name"], "Nyttnamn", token)
        self.assertEqual(after["id"]["sub"], t["id"]["sub"])
        self.assertEqual(b.userinfo(after["access_token"])[1]["given_name"], "Nyttnamn")
        before = fetches()
        self.refreshed(b, after)
        self.assertEqual(fetches(), before, "the fetch time was recorded")

    def test_scoutnet_down_issues_the_token_with_the_stored_data(self):
        b, t = self.login()
        rename()
        age_data(61)
        mock("outage", {"enabled": True})
        self.assertEqual(self.refreshed(b, t)["id"]["given_name"], "Förälder")

    def test_scoutnet_timeout_issues_the_token_with_the_stored_data(self):
        b, t = self.login()
        rename()
        age_data(61)
        mock("delay", {"ms": 6000})
        start = time.monotonic()
        self.assertEqual(self.refreshed(b, t)["id"]["given_name"], "Förälder")
        self.assertLess(time.monotonic() - start, 5, "short timeout")

    def assert_served_in_outage(self, client, age, served):
        """With Scoutnet down, data `age` minutes old is either still issued or refused."""
        b, t = self.login(client)
        mock("outage", {"enabled": True})
        age_data(age)
        if served:
            self.refreshed(b, t)
        else:
            self.assert_refused(b, t)

    def test_outage_cap_of_the_standard_class_is_a_day(self):
        b, t = self.login()
        mock("outage", {"enabled": True})
        age_data(23 * 60)
        t = self.refreshed(b, t)
        age_data(25 * 60)
        self.assert_refused(b, t)
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"), params)

    def test_outage_cap_of_the_low_class_is_a_week(self):
        self.assert_served_in_outage(LOW, age=25 * 60, served=True)
        reset_world(USERNAME)
        self.assert_served_in_outage(LOW, age=8 * 24 * 60, served=False)

    def test_high_level_client_is_refused_at_once_when_scoutnet_is_down(self):
        self.assert_served_in_outage(HIGH, age=10, served=True)
        reset_world(USERNAME)
        self.assert_served_in_outage(HIGH, age=20, served=False)

    def test_an_unanswered_user_is_not_asked_about_again_for_a_while(self):
        b, t = self.login()
        rename()
        mock("outage", {"enabled": True})
        age_data(61)
        t = self.refreshed(b, t)
        mock("outage", {"enabled": False})
        before = fetches()
        self.assertEqual(self.refreshed(b, t)["id"]["given_name"], "Förälder")
        self.assertEqual(fetches(), before)

    def test_too_many_requests_is_an_outage(self):
        b, t = self.login()
        mock("outage", {"enabled": True, "status": 429})
        age_data(61)
        self.refreshed(b, t)

    def test_a_refusing_scoutnet_refuses_the_refresh(self):
        b, t = self.login()
        mock("outage", {"enabled": True, "status": 403})
        age_data(61)
        self.assert_refused(b, t)

    def test_a_removed_member_is_refused(self):
        b, t = self.login()
        mock("remove-member/forelder-a")
        age_data(61)
        self.assert_refused(b, t)
        self.assertIsNotNone(kc_user(USERNAME), "the user and its data are kept")

    def test_max_age_and_prompt_login_ask_for_the_password_again(self):
        b, t = self.login()
        time.sleep(2)
        kind, params = b.authorize(max_age=3600, login_hint=A[1])
        self.assertEqual(kind, "callback")
        self.assertEqual(b.tokens(params)["id"]["auth_time"], t["id"]["auth_time"], "single sign-on is not a new login")
        for demand in ({"prompt": "login"}, {"max_age": 1}):
            kind, page = b.authorize(login_hint=A[1], **demand)
            self.assertEqual((kind, getattr(page, "id", page)), ("page", "login.ftl"), demand)
        kind, params = b.submit(page, {"username": A[1], "password": A[3], "rememberMe": "on"})
        self.assertEqual(kind, "callback")
        self.assertGreater(b.tokens(params)["id"]["auth_time"], t["id"]["auth_time"])

    def test_token_exchange_is_refused(self):
        b = Browser("e2e-exchange-client")
        b.scope, b.secret = "openid profile email", {"client_secret": "e2e-exchange-secret"}
        t = b.login_tokens(A)
        status, _, body = b.request(f"{OIDC}/token", data=dict(
            grant_type="urn:ietf:params:oauth:grant-type:token-exchange", client_id=b.client,
            subject_token=t["access_token"], subject_token_type="urn:ietf:params:oauth:token-type:access_token",
            **b.secret))
        self.assertEqual((status, json.loads(body)), (400, {
            "error": "invalid_request", "error_description": "Token exchange is not supported by ScoutID"}))

    def test_rejected_key_refuses_the_refresh(self):
        b, t = self.login()
        mock("revoke-tokens/forelder-a")
        age_data(61)
        self.assert_refused(b, t)
        self.assert_refused(b, t)

    def test_expired_key_is_renewed_and_kept(self):
        b, t = self.login()
        mock("expire-tokens/forelder-a")
        rename()
        t = self.assert_fetches_on_refresh(b, t, age=61, expected=1)
        self.assertEqual(t["id"]["given_name"], "Nyttnamn")
        rename("Ännunyare")
        t = self.assert_fetches_on_refresh(b, t, age=61, expected=1)
        self.assertEqual(t["id"]["given_name"], "Ännunyare", "the renewed key was stored")

    def test_without_a_key_refresh_works_only_within_the_window(self):
        b, t = self.login(remember=False)
        self.assertLessEqual(t["refresh_expires_in"], 3600, "the session lasts the freshness window")
        t = self.assert_fetches_on_refresh(b, t, age=50, expected=0)
        age_data(61)
        self.assert_refused(b, t)

    def test_high_level_client_allows_15_minutes(self):
        b, t = self.login(HIGH)
        t = self.assert_fetches_on_refresh(b, t, age=10, expected=0)
        self.assert_fetches_on_refresh(b, t, age=20, expected=1)

    def test_high_level_client_without_a_key_is_refused_after_15_minutes(self):
        b, t = self.login(HIGH, remember=False)
        age_data(20)
        self.assert_refused(b, t)

    def test_standard_client_allows_more_than_the_admin_class(self):
        b, t = self.login()
        self.assert_fetches_on_refresh(b, t, age=20, expected=0)

    def test_low_client_allows_a_day(self):
        b, t = self.login(LOW)
        t = self.assert_fetches_on_refresh(b, t, age=23 * 60, expected=0)
        self.assert_fetches_on_refresh(b, t, age=25 * 60, expected=1)

    def test_silent_auth_uses_the_clients_freshness(self):
        b, _ = self.login(HIGH)
        rename()
        age_data(20)
        before = fetches()
        kind, params = b.authorize(prompt="none")
        self.assertIn("code", params)
        self.assertEqual(b.tokens(params)["id"]["given_name"], "Nyttnamn")
        self.assertEqual(fetches(), before + 1)

    def test_silent_auth_without_a_key_needs_a_login_for_the_high_level_client(self):
        b, _ = self.login(HIGH, remember=False)
        age_data(20)
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"), params)

    def test_offline_token_refresh_is_checked_too(self):
        b, t = self.login(scope="openid profile offline_access")
        self.assertIn("offline_access", t["scope"])
        b.logout(t["id_token"])   # an offline token outlives the login session
        rename()
        after = self.assert_fetches_on_refresh(b, t, age=61, expected=1)
        self.assertEqual(after["id"]["given_name"], "Nyttnamn")
        mock("revoke-tokens/forelder-a")
        age_data(61)
        self.assert_refused(b, after)

    def test_offline_access_is_not_a_default_scope(self):
        _, t = self.login()
        self.assertNotIn("offline_access", t["scope"])
        self.assertNotIn("offline_access", [s["name"] for s in kc_admin("default-default-client-scopes")])

    def test_concurrent_refreshes_cause_one_fetch(self):
        sessions = [self.login() for _ in range(5)]
        rename()
        age_data(61)
        mock("delay", {"ms": 1000})
        before = fetches()
        with ThreadPoolExecutor(len(sessions)) as pool:
            results = list(pool.map(lambda s: s[0].refresh(s[1]), sessions))
        self.assertEqual([(status, t.get("id", {}).get("given_name")) for status, t in results],
                         [(200, "Nyttnamn")] * 5)
        self.assertEqual(fetches() - before, 1)


class IdentityProviderLogin(unittest.TestCase):
    """A login through an identity provider (here the fake BankID) runs the same freshness check, in the
    post login flow the chart ships and an admin sets on the provider."""

    IDP = "identity-provider/instances/bankid"

    def setUp(self):
        reset_world(USERNAME)
        idp = kc_admin(self.IDP)
        kc_admin(self.IDP, "PUT", {**idp, "postBrokerLoginFlowAlias": "ScoutID post broker login"})
        self.addCleanup(kc_admin, self.IDP, "PUT", idp)
        Browser().login_tokens(A, remember=True)
        fake = kc_admin("users?exact=true&username=forelder-a", realm="fake-bankid")[0]
        kc_admin(f"users/{kc_user(USERNAME)['id']}/federated-identity/bankid", "POST",
                 {"identityProvider": "bankid", "userId": fake["id"], "userName": "forelder-a"})

    def bankid_login(self):
        b = Browser()
        kind, page = b.authorize()
        url = next(p["loginUrl"] for p in page.kc["social"]["providers"] if p["alias"] == "bankid")
        kind, page = b.follow(urllib.parse.urljoin(KC, url.replace("&amp;", "&")))
        action = html.unescape(re.search(r'<form id="kc-form-login"[^>]* action="([^"]+)"', page.body).group(1))
        return b.follow(action, data={"username": "forelder-a", "password": "forelder-a"})

    def test_stale_data_is_fetched_before_the_login(self):
        rename()
        age_data(61)
        before = fetches()
        kind, params = self.bankid_login()
        self.assertEqual(kind, "callback")
        self.assertEqual(fetches(), before + 1)

    def test_data_that_cannot_be_refreshed_refuses_the_login(self):
        mock("revoke-tokens/forelder-a")
        age_data(61)
        kind, page = self.bankid_login()
        self.assertEqual((kind, page.id), ("page", "error.ftl"))
        self.assertIn("för gamla", page.kc["message"]["summary"])


if __name__ == "__main__":
    unittest.main()
