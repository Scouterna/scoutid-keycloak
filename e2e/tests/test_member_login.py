"""Area: a member logs in with the password, and what the services and the browser then have.

One account per browser here; several are in test_accounts.py.
"""
import json
import time
import unittest

from .lib import (A, B, BARE, BARE_SCOPE, D, SERVICE, Browser, account, end_sessions, kc_user, live_sessions, log_in,
                  mock, password, reset_world, set_user_attribute, stored_tokens)

USER_A, USER_D = f"{A[1]}@scoutnet", f"{D[1]}@scoutnet"
FORELDER_C = ("forelder-c", "9100003", "190001030003", "losenC")  # exists, but is not a member

EXPECTED_A = {
    "preferred_username": USER_A,
    "name": "Förälder A", "given_name": "Förälder", "family_name": "A",
    "birthdate": "1980-01-01", "locale": "sv", "scoutnet_member_no": A[1],
    "email": "forelder.a@example.test", "scouterna_email": "forelder.a@scout.example.test",
    "primary_group_name": "Testkåren Alfa", "primary_group_no": "999",
}


def make_fetch_due():
    """Two hours back: past the fetch interval, but not so old that data is refused while Scoutnet is down."""
    set_user_attribute(kc_user(USER_A), "scoutnet_last_fetch", str(int((time.time() - 2 * 3600) * 1000)))


def persistent_tokens():
    return sum(p["persistentTokens"] for p in mock("state")["people"])


def rename(first):
    mock("rename/forelder-a", {"first": first, "last": "Ändrat"})


class MemberLogin(unittest.TestCase):
    def device_cookie_days(self, b):
        cookie = next(c for c in b.jar if c.name == "SCOUTID_DEVICE")
        self.assertTrue(cookie.has_nonstandard_attr("HttpOnly"))
        return round((cookie.expires - time.time()) / 86400)

    def assert_login_form(self, kind, page):
        self.assertEqual((kind, getattr(page, "id", page)), ("page", "login.ftl"))

    def test_a_member_logs_in_with_any_username_and_the_service_gets_their_data(self):
        """A member logs in with member number, personnummer or email, and the service learns who they are and
        what they are in Scouterna, but never the personnummer."""
        reset_world(USER_A, USER_D)
        _, page = Browser().authorize()
        realm = page.kc["realm"]
        self.assertEqual((realm.get("rememberMe"), realm.get("registrationAllowed"), realm.get("resetPasswordAllowed")),
                         (True, False, False))

        # 10-digit personnummer are not tested: the provider reads them as born in the last 100 years.
        subs = set()
        for username in (A[1], A[2], "19000101-0001", "forelder.a@example.test"):
            with self.subTest(username=username):
                b = Browser()
                t = b.login_tokens(A, username=username)
                self.assertEqual(t["id"]["preferred_username"], USER_A)
                subs.add(t["id"]["sub"])
        self.assertEqual(len(subs), 1, "same Keycloak user for every username form")

        status, info = b.userinfo(t["access_token"])
        self.assertEqual(status, 200)
        for where, claims in (("id", t["id"]), ("at", t["at"]), ("userinfo", info)):
            for claim, value in EXPECTED_A.items():
                with self.subTest(where=where, claim=claim):
                    self.assertEqual(claims.get(claim), value)
        self.assertNotIn(A[1], t["id"]["sub"], "sub is opaque")
        self.assertEqual((t["at"]["sub"], info["sub"]), (t["id"]["sub"],) * 2)
        for scope in ("openid", "profile", "email", "phone", "scoutnet-memberships"):
            self.assertIn(scope, t["at"]["scope"].split())
        group = t["id"]["memberships"]["groups"]["999"]
        self.assertEqual((group["name"], group["is_primary"]), ("Testkåren Alfa", True))
        self.assertEqual([(r["id"], r["key"]) for r in group["roles"]], [(121, "nomination_committee")])
        troop = t["id"]["memberships"]["troops"]["5001"]
        self.assertEqual((troop["groupId"], [(r["id"], r["key"]) for r in troop["roles"]]), (999, [(11, "leader")]))
        self.assertIn("memberships", info)
        self.assertIsInstance(t["id"].get("group_emails_json", {}), dict)
        self.assertNotIn(A[2], json.dumps([t["id"], t["at"], info]))
        self.assertNotIn("personnummer", t["id"])
        self.assertEqual((t["id"]["scoutid_relation"], t["at"]["scoutid_relation"]), ("self", "self"))
        self.assertNotIn("act", t["id"])
        self.assertEqual(b.userinfo(t["access_token"] + "x")[0], 401)

        m = Browser().login_tokens(D)["id"]["memberships"]
        self.assertEqual(m["groups"]["998"]["name"], "Testkåren Beta")
        self.assertEqual([r["key"] for r in m["groups"]["998"]["roles"]], ["group_leader"])
        self.assertEqual([r["key"] for r in m["troops"]["5101"]["roles"]], ["leader"])

    def test_refused_logins_stay_on_the_form(self):
        """A wrong password, an unknown number, a non-member or Scoutnet being down: the form again, with a message."""
        reset_world(USER_A)
        for what, who, form, outage in (("wrong password", A, {"password": "fel-losenord"}, False),
                                        ("unknown user", A, {"username": "9999999"}, False),
                                        ("not a member", FORELDER_C, {}, False),
                                        ("Scoutnet down", A, {}, True)):
            with self.subTest(what):
                mock("outage", {"enabled": outage})
                try:
                    kind, page = Browser().login(who, **form)
                finally:
                    mock("outage", {"enabled": False})
                self.assert_login_form(kind, page)
                self.assertTrue(page.error, what)

    def test_a_service_with_only_profile_and_email(self):
        """A service that asks for less gets less, and single sign-on works for it too."""
        reset_world(USER_A)
        b = Browser(BARE)
        t = b.login_tokens(A, **BARE_SCOPE)
        self.assertEqual(t["at"]["sub"], t["id"]["sub"])
        self.assertEqual((t["at"]["email"], t["at"]["preferred_username"]), (EXPECTED_A["email"], USER_A))
        self.assertNotIn("memberships", t["at"])
        self.assertEqual(t["at"]["scoutid_relation"], "self")
        self.assertEqual(b.authorize(prompt="none", **BARE_SCOPE)[0], "callback")

    def test_single_sign_on_logout_and_refresh(self):
        """Without remember-me the member is signed on for a while, until they log out."""
        reset_world(USER_A)
        b = Browser()
        t = b.login_tokens(A)
        self.assertIn("KEYCLOAK_IDENTITY", b.cookie_names())
        fetches = mock("state")["profileFetches"]
        self.assertEqual(b.authorize(prompt="none")[0], "callback")
        self.assertEqual(mock("state")["profileFetches"], fetches, "the password login counts as a fetch")
        status, body = b.refresh(t)
        self.assertEqual(status, 200, body)
        self.assert_login_form(*b.authorize(prompt="login"))

        kind, _ = b.logout(t["id_token"])
        self.assertEqual(kind, "callback", "redirected to post_logout_redirect_uri")
        self.assertEqual(Browser().userinfo(t["access_token"])[0], 401)
        kind, page = b.authorize()
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        self.assertTrue(page.kc["accounts"][0]["expired"], "the account stays in the list, signed out")
        self.assert_login_form(*Browser().authorize())

    def test_remember_me_keeps_the_member_signed_in_and_up_to_date(self):
        """With remember-me the member stays signed in across browser restarts, and their data follows Scoutnet."""
        reset_world(USER_A)
        b = Browser()
        before = b.login_tokens(A, remember=True)
        self.assertEqual(persistent_tokens(), 1)
        # SCOUTID_DEPLOYMENT_NAME (compose.yaml): another app id than production's, so neither replaces the other.
        last = mock("state")["logins"][-1]
        self.assertEqual((last["appId"], last["appName"]), ("scoutid-keycloak-e2e-scoutid", "ScoutID (e2e)"))
        self.assertEqual(self.device_cookie_days(b), 90)

        def silent_login():
            fetched = mock("state")["profileFetches"]
            kind, params = b.authorize(prompt="none")
            self.assertEqual(kind, "callback", getattr(params, "id", params))
            return b.tokens(params)["id"], mock("state")["profileFetches"] - fetched

        claims, fetches = silent_login()
        self.assertEqual((claims["scoutnet_member_no"], fetches), (A[1], 0))
        rename("Nyttnamn")
        make_fetch_due()
        claims, fetches = silent_login()
        self.assertEqual((claims["given_name"], claims["family_name"], fetches), ("Nyttnamn", "Ändrat", 1))
        self.assertEqual(claims["sub"], before["id"]["sub"])

        make_fetch_due()
        rename("Senare")
        mock("outage", {"enabled": True})
        try:
            claims, _ = silent_login()
            self.assertEqual(claims["given_name"], "Nyttnamn", "the stored data while Scoutnet is down")
        finally:
            mock("outage", {"enabled": False})

        b.jar.clear_session_cookies()  # the browser is closed and opened again
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

    def test_without_remember_me_nothing_is_kept_past_the_window(self):
        """Without remember-me no Scoutnet token is kept: after a browser restart, or once the data is old, the
        member types the password again. The accounts stay listed."""
        reset_world(USER_A, f"{B[1]}@scoutnet")
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        self.assertEqual(persistent_tokens(), 0)
        self.assertEqual([login["appId"] for login in mock("state")["logins"]], [None, None])
        self.assertEqual(self.device_cookie_days(b), 90, "the list does not depend on remember-me")
        b.jar.clear_session_cookies()
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"))
        _, page = b.authorize()
        self.assertEqual(page.id, "account-chooser.ftl")
        self.assertEqual([a["expired"] for a in page.kc["accounts"]], [True, True])
        _, page = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual((page.id, page.kc["login"]["username"]), ("login.ftl", A[1]))

        due = Browser()
        due.login_tokens(A)
        make_fetch_due()
        self.assert_login_form(*due.authorize(login_hint=A[1]))

        end_sessions(A)
        unticked = Browser()
        log_in(unticked, A, SERVICE, remember=True)
        _, page = unticked.authorize(prompt="login")
        self.assertEqual(password(unticked, page, A)[0], "callback")
        self.assertEqual(live_sessions(A), 1, "the remembered session ended")
        unticked.jar.clear_session_cookies()
        kind, params = unticked.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"))

    def test_a_revoked_scoutnet_token_sends_the_member_to_the_prefilled_form(self):
        """The member revoked ScoutID in Scoutnet: the next fetch asks for the password, and the token is gone."""
        reset_world(USER_A)
        b = Browser()
        b.login_tokens(A, remember=True)
        mock("revoke-tokens/forelder-a")
        make_fetch_due()
        kind, page = b.authorize(login_hint=A[1])
        self.assert_login_form(kind, page)
        self.assertEqual(page.kc["login"]["username"], A[1])
        self.assertEqual(stored_tokens(USER_A), [])
        self.assertEqual(password(b, page, A, remember=True)[0], "callback")
        self.assertEqual(live_sessions(A), 1, "the password login reuses the account's session")
