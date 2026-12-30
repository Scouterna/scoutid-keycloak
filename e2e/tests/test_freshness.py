"""Area: data freshness (docs/sessions-and-freshness.md).

Tokens carry Scoutnet data no older than the client's security level allows: standard 60 minutes,
low 24 hours, high 15 minutes. Data is made old by moving the user's `scoutnet_last_fetch`
back through the admin API; the mock Scoutnet counts the fetches.
"""
import html, re, time, unittest, urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .lib import A, KC, Browser, kc_admin, kc_user, mock, reset_world, set_user_attribute

USERNAME = f"{A[1]}@scoutnet"
STANDARD, HIGH, LOW = "e2e-client", "e2e-high-client", "e2e-low-client"
HOUR, DAY = 60, 24 * 60   # ages are in minutes


def age_data(minutes):
    set_user_attribute(kc_user(USERNAME), "scoutnet_last_fetch", str(int((time.time() - minutes * 60) * 1000)))


def fetches():
    return mock("state")["profileFetches"]


def rename(first="Nyttnamn"):
    mock("rename/forelder-a", {"first": first, "last": "Ändrat"})


class Freshness(unittest.TestCase):
    def setUp(self):
        reset_world(USERNAME)

    def login(self, client=STANDARD, remember=True, **kw):
        b = Browser(client)
        if client != STANDARD:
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

    def assert_login_required(self, browser):
        kind, params = browser.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"), params)

    def test_stale_data_is_fetched_once_and_reaches_every_token(self):
        """A service gets Scoutnet data at most an hour old: a refresh of older data fetches it, once."""
        b, t = self.login()
        rename()
        t = self.assert_fetches_on_refresh(b, t, age=50, expected=0)
        self.assertEqual(t["id"]["given_name"], "Förälder")
        after = self.assert_fetches_on_refresh(b, t, age=61, expected=1)
        for token in ("id", "at"):
            self.assertEqual(after[token]["given_name"], "Nyttnamn", token)
        self.assertEqual(after["id"]["sub"], t["id"]["sub"])
        self.assertEqual(b.userinfo(after["access_token"])[1]["given_name"], "Nyttnamn")
        before = fetches()
        self.refreshed(b, after)
        self.assertEqual(fetches(), before, "the fetch time was recorded")

    def test_each_security_level_has_its_window(self):
        """High level services get data at most 15 minutes old, standard ones an hour, low level ones a day. Without a
        stored Scoutnet key (no remember-me) the data cannot be fetched again, so the service is refused."""
        # first, while no key is stored
        b, t = self.login(HIGH, remember=False)
        age_data(20)
        self.assert_refused(b, t)
        b, t = self.login(remember=False)
        self.assertLessEqual(t["refresh_expires_in"], 3600, "the session lasts the freshness window")
        t = self.assert_fetches_on_refresh(b, t, age=50, expected=0)
        age_data(61)
        self.assert_refused(b, t)

        for client, ages in ((HIGH, ((10, 0), (20, 1))), (STANDARD, ((20, 0),)),
                             (LOW, ((23 * HOUR, 0), (25 * HOUR, 1)))):
            with self.subTest(client=client):
                b, t = self.login(client)
                for age, expected in ages:
                    t = self.assert_fetches_on_refresh(b, t, age, expected)

    def test_scoutnet_down_serves_stored_data_up_to_the_cap(self):
        """Scoutnet being down, slow or busy does not log anyone out, until the data is too old for the service."""
        b, t = self.login()
        rename()
        mock("outage", {"enabled": True})
        age_data(61)
        t = self.refreshed(b, t)
        self.assertEqual(t["id"]["given_name"], "Förälder")
        mock("outage", {"enabled": False})
        before = fetches()
        self.assertEqual(self.refreshed(b, t)["id"]["given_name"], "Förälder")
        self.assertEqual(fetches(), before, "an unanswered user is not asked about again for a while")

        b, t = self.login()   # a password login ends that pause
        rename("Senare")
        age_data(61)
        mock("delay", {"ms": 6000})
        start = time.monotonic()
        self.assertEqual(self.refreshed(b, t)["id"]["given_name"], "Nyttnamn")
        self.assertLess(time.monotonic() - start, 5, "short timeout")
        mock("delay", {"ms": 0})

        b, t = self.login()
        mock("outage", {"enabled": True, "status": 429})
        age_data(61)
        self.refreshed(b, t)

        for client, served, refused in ((STANDARD, 23 * HOUR, 25 * HOUR), (LOW, 25 * HOUR, 8 * DAY), (HIGH, 10, 20)):
            with self.subTest(cap=client):
                reset_world(USERNAME)
                b, t = self.login(client)
                mock("outage", {"enabled": True})
                age_data(served)
                t = self.refreshed(b, t)
                age_data(refused)
                self.assert_refused(b, t)
                if client == STANDARD:
                    self.assert_login_required(b)

    def test_scoutnet_saying_no_refuses_the_token(self):
        """When Scoutnet answers that the person or ScoutID may not have the data, the service gets no new token."""
        for what, path, body in (("refused", "outage", {"enabled": True, "status": 403}),
                                 ("member removed", "remove-member/forelder-a", None),
                                 ("key revoked", "revoke-tokens/forelder-a", None)):
            with self.subTest(what):
                reset_world(USERNAME)
                b, t = self.login()
                mock(path, body)
                age_data(61)
                self.assert_refused(b, t)
                self.assert_refused(b, t)
                self.assertIsNotNone(kc_user(USERNAME), "the user and its data are kept")

    def test_silent_login_follows_the_security_level(self):
        """Single sign-on to a high level service is no way around its 15 minutes."""
        b, _ = self.login(HIGH, remember=False)
        age_data(20)
        self.assert_login_required(b)
        b, _ = self.login(HIGH)
        rename()
        age_data(20)
        before = fetches()
        kind, params = b.authorize(prompt="none")
        self.assertIn("code", params)
        self.assertEqual(b.tokens(params)["id"]["given_name"], "Nyttnamn")
        self.assertEqual(fetches(), before + 1)

    def test_offline_tokens_are_checked_too_and_never_by_default(self):
        """A service only gets an offline token if it asks, and it is held to the same freshness."""
        _, t = self.login()
        self.assertNotIn("offline_access", t["scope"])
        self.assertNotIn("offline_access", [s["name"] for s in kc_admin("default-default-client-scopes")])
        b, t = self.login(scope="openid profile offline_access")
        self.assertIn("offline_access", t["scope"])
        b.logout(t["id_token"])   # an offline token outlives the login session
        rename()
        after = self.assert_fetches_on_refresh(b, t, age=61, expected=1)
        self.assertEqual(after["id"]["given_name"], "Nyttnamn")
        mock("revoke-tokens/forelder-a")
        age_data(61)
        self.assert_refused(b, after)

    def test_concurrent_refreshes_cause_one_fetch(self):
        """Five services refreshing at once ask Scoutnet once."""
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

    def test_an_identity_provider_login_runs_the_same_check(self):
        """Logging in through an identity provider gives the service no older data than a password does."""
        rename()
        age_data(61)
        before = fetches()
        kind, _ = self.bankid_login()
        self.assertEqual(kind, "callback")
        self.assertEqual(fetches(), before + 1)

        mock("revoke-tokens/forelder-a")
        age_data(61)
        kind, page = self.bankid_login()
        self.assertEqual((kind, page.id), ("page", "error.ftl"))


if __name__ == "__main__":
    unittest.main()
