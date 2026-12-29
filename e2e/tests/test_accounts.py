"""Area: the one ScoutID login of every service, with several Scoutnet accounts in one browser: the account
chooser, its remove mode, logging out, prompts and login_hint, signed out accounts and the device cookie.

Pages are read from the kcContext; the tests rely only on the form field names of the page contract
(`selectedAccount`, `action` = add | manage | done | remove), not on markup.
"""
import base64
import html
import json
import re
import time
import unittest

from .lib import (A, B, BARE, BARE_SCOPE, D, OTHER, SERVICE, Browser, account, confirm_logout, copy_cookies,
                  end_sessions, kc_admin, kc_user, live_sessions, log_in, logout_page, member_no, mock, nos, password, reset_world,
                  sub_of, who_gets_in)

USERS = [f"{w[1]}@scoutnet" for w in (A, B, D)]
UNKNOWN = "9100999"


class MultiAccountBase(unittest.TestCase):
    def setUp(self):
        reset_world(*USERS)

    def assert_page(self, kind, page, page_id):
        self.assertEqual((kind, getattr(page, "id", page)), ("page", page_id))

    def assert_member(self, b, result, who):
        kind, params = result
        self.assertEqual(kind, "callback", getattr(params, "id", params))
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], who[1])

    def two_accounts(self):
        """A, then B, at SERVICE: SERVICE is bound to B, OTHER to nothing."""
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        return b


class Accounts(MultiAccountBase):
    def test_two_members_share_a_browser(self):
        """A family computer: the chooser asks who is using it; silent requests get each service's own account."""
        b = Browser()
        sub_a = sub_of(b, log_in(b, A, SERVICE)[1])
        log_in(b, A, BARE, **BARE_SCOPE)
        self.assertEqual(live_sessions(A), 1, "a second login of the same account reuses its session")

        b.client = SERVICE
        kind, page = b.authorize(prompt="select_account")
        self.assert_page(kind, page, "account-chooser.ftl")
        self.assertEqual([a["memberNo"] for a in page.kc["accounts"]], [A[1]])
        self.assertFalse(page.kc.get("canAddChild"))
        kind, page = b.submit(page, {"action": "add"})
        self.assert_page(kind, page, "login.ftl")
        self.assertIn("addAccountBackUrl", page.kc, "the password form offers a way back to the chooser")
        sub_b = sub_of(b, password(b, page, B)[1])
        self.assertNotEqual(sub_a, sub_b)

        b.client = OTHER   # no binding yet, and two accounts to choose from
        kind, page = b.authorize()
        self.assert_page(kind, page, "account-chooser.ftl")
        self.assertEqual(sorted(a["memberNo"] for a in page.kc["accounts"]), [A[1], B[1]])
        self.assertFalse(page.kc["removeMode"])
        self.assertFalse(page.kc.get("canAddChild"))
        self.assertFalse(any(a.get("expired") or a.get("guardian") for a in page.kc["accounts"]))
        kind, params = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual((kind, sub_of(b, params)), ("callback", sub_a))

        for _ in range(2):
            self.assertEqual(who_gets_in(b, OTHER), A[1])
            self.assertEqual(who_gets_in(b, SERVICE), B[1])

        b.client = SERVICE
        kind, page = b.authorize(prompt="select_account")
        self.assert_page(kind, page, "account-chooser.ftl")
        self.assertEqual(len(page.kc["accounts"]), 2)
        self.assert_member(b, b.submit(page, {"selectedAccount": account(page, A)["key"]}), A)
        self.assertEqual(who_gets_in(b, SERVICE), A[1], "choosing updates the binding")

        _, page = b.authorize(prompt="select_account")
        self.assert_member(b, b.submit(page, {"selectedAccount": account(page, B)["key"]}), B)
        self.assertEqual(who_gets_in(b, OTHER), A[1], "the bound account, not the last used one")

    def test_one_account_is_offered_in_the_chooser_and_used_silently(self):
        """Also with one account the member sees who they continue as; silent requests are single sign-on."""
        b = Browser()
        log_in(b, A, SERVICE)
        for client in (SERVICE, OTHER, BARE):
            b.client = client
            kind, page = b.authorize(**(BARE_SCOPE if client == BARE else {}))
            self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1]]), client)
            self.assert_member(b, b.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]}), A)
            self.assertEqual(who_gets_in(b, client), A[1], client)
        self.assertEqual(live_sessions(A), 1)
        # D19: a session from before this flow (only Keycloak's cookies) keeps its login
        for c in [c for c in b.jar if c.name == "SCOUTID_DEVICE"]:
            b.jar.clear(c.domain, c.path, c.name)
        self.assertEqual(who_gets_in(b, OTHER), A[1])
        self.assertIn("SCOUTID_DEVICE", b.cookie_names())
        self.assertEqual(live_sessions(A), 1)
        for prompt in ({}, {"prompt": "select_account"}):
            self.assert_page(*Browser(SERVICE).authorize(**prompt), "login.ftl")

        # Documented limit (docs/multi-account.md): with no device cookie there is no binding information at all, so
        # the session of KEYCLOAK_IDENTITY (the last used account, as Keycloak's own login would give) is adopted.
        b = Browser()
        log_in(b, B, OTHER)   # B has consented to OTHER, or prompt=none could not answer with tokens
        log_in(b, A, OTHER, prompt="select_account")   # OTHER is now bound to A
        log_in(b, B, SERVICE, prompt="select_account")   # B is the last used account
        b.client = OTHER
        self.assert_member(b, b.authorize(prompt="none"), A)   # the binding, while there is one
        log_in(b, B, SERVICE, prompt="select_account")
        for c in [c for c in b.jar if c.name == "SCOUTID_DEVICE"]:
            b.jar.clear(c.domain, c.path, c.name)
        b.client = OTHER
        self.assert_member(b, b.authorize(prompt="none"), B)

    def test_silent_and_hinted_requests(self):
        """What a service gets with prompt=none and login_hint. A hint is followed without a page only to the account
        the service used last; another live account is offered in the chooser, listed first. With prompt=none only the
        bound account (or the only live one of a service without binding) is used, and nothing else may depend on whether
        the hint names an account of the device."""
        one = Browser()
        log_in(one, A, SERVICE)
        two = self.two_accounts()
        nobody = Browser()

        def check(b, client, args, expected):
            b.client = client
            kind, res = b.authorize(**args)
            what, value = expected
            if what == "silent":
                self.assert_member(b, (kind, res), value)
            elif what == "chooser":
                self.assert_page(kind, res, "account-chooser.ftl")
                self.assertEqual(len(res.kc["accounts"]), value)
            elif what == "login":
                self.assert_page(kind, res, "login.ftl")
                self.assertEqual(res.kc["login"].get("username"), value)
            else:
                self.assertEqual((kind, res.get("error")), ("callback", value))
                self.assertNotIn("code", res)
                self.assertIn("state", res)
            return res

        for name, b, client, args, expected in (
                ("one account, hint to another", one, SERVICE, {"login_hint": B[1]}, ("chooser", 1)),
                ("unbound service, hint to the only account", one, OTHER, {"login_hint": A[1]}, ("chooser", 1)),
                ("no account, silent", nobody, SERVICE, {"prompt": "none"}, ("error", "login_required")),
                ("no account", nobody, SERVICE, {}, ("login", None)),
                ("no account, select", nobody, SERVICE, {"prompt": "select_account"}, ("login", None)),
                ("hint to the bound account", two, SERVICE, {"login_hint": B[1]}, ("silent", B)),
                ("username as hint", two, SERVICE, {"login_hint": f"{B[1]}@scoutnet"}, ("silent", B)),
                ("email is not a hint", two, SERVICE, {"login_hint": "forelder.b@example.test"}, ("chooser", 2)),
                ("hint and select_account", two, SERVICE, {"login_hint": A[1], "prompt": "select_account"}, ("chooser", 2)),
                ("silent, bound", two, SERVICE, {"prompt": "none"}, ("silent", B)),
                ("silent, unbound", two, OTHER, {"prompt": "none"}, ("error", "account_selection_required"))):
            with self.subTest(name):
                res = check(b, client, args, expected)
                if name == "one account, hint to another":
                    self.assertEqual(nos(res), [A[1]])
                    self.assert_page(*b.submit(res, {"action": "add"}), "login.ftl")

        # a hint to an account of the device, to an unknown member or to an email: the same answer, and no tokens
        answers = set()
        for hint in (A[1], UNKNOWN, "forelder.a@example.test"):
            res = check(two, SERVICE, {"prompt": "none", "login_hint": hint}, ("error", "account_selection_required"))
            answers.add((res.get("error"), res.get("error_description")))
        self.assertEqual(len(answers), 1, answers)

        # interactive, a live account the service is not bound to: the chooser, with that account first
        for client, hint in ((SERVICE, A), (OTHER, B), (OTHER, A)):
            page = check(two, client, {"login_hint": hint[1]}, ("chooser", 2))
            self.assertEqual(member_no(page.kc["accounts"][0]), hint[1], (client, hint[0]))
        self.assert_member(two, two.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]}), A)
        check(two, OTHER, {"login_hint": A[1]}, ("silent", A))   # bound now

        end_sessions(A)
        two.client = OTHER
        kind, page = two.authorize(login_hint=A[1])
        self.assert_page(kind, page, "login.ftl")
        self.assertEqual(page.kc["login"]["username"], A[1])
        self.assert_member(two, password(two, page, A), A)

        # the account OTHER is bound to is signed out: the only live one is not given in its place
        b = Browser()
        log_in(b, A, OTHER)
        log_in(b, B, SERVICE)
        end_sessions(A)
        check(b, OTHER, {"prompt": "none"}, ("error", "account_selection_required"))
        check(b, OTHER, {}, ("chooser", 2))

        end_sessions(A)
        end_sessions(B)
        check(one, SERVICE, {"prompt": "none"}, ("error", "login_required"))
        for hint in (A[1], UNKNOWN):
            check(two, SERVICE, {"prompt": "none", "login_hint": hint}, ("error", "login_required"))

    def remove_mode(self, b):
        _, page = b.authorize(prompt="select_account")
        kind, page = b.submit(page, {"action": "manage"})
        self.assertEqual((kind, page.id, page.kc["removeMode"]), ("page", "account-chooser.ftl", True))
        return page

    def log_out_all(self, b):
        offer = logout_page(b).kc["scoutidLogoutAll"]
        kind, page = b.follow(offer["action"], data={"token": offer["token"], "client_id": SERVICE})
        self.assertEqual((kind, page.id, page.status), ("page", "signed-out.ftl", 200))
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 0))

    def test_leaving_a_shared_computer(self):
        """Removing an account, logging out of one, or logging out all: what is left behind is what was not left."""
        b = self.two_accounts()
        page = self.remove_mode(b)
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": account(page, A)["key"]})
        self.assertEqual((page.id, page.kc["removeMode"], nos(page)), ("account-chooser.ftl", True, [B[1]]))
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 1))
        kind, page = b.submit(page, {"action": "done"})   # back to the chooser, nobody is logged in by it
        self.assertEqual((kind, page.id, page.kc["removeMode"]), ("page", "account-chooser.ftl", False))
        self.assertEqual(who_gets_in(b, SERVICE), B[1])
        page = self.remove_mode(b)
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": page.kc["accounts"][0]["key"]})
        self.assert_page(kind, page, "login.ftl")
        self.assertEqual(live_sessions(B), 0)

        # RP-initiated logout, of the last used account and of another one
        for leaving, staying in ((B, A), (A, B)):
            with self.subTest(leaving=leaving[0]):
                reset_world(*USERS)
                b = Browser()
                tokens = {A: b.tokens(log_in(b, A, SERVICE)[1])}
                b.client = OTHER
                tokens[B] = b.tokens(log_in(b, B, OTHER)[1])
                b.client = SERVICE if leaving == A else OTHER
                kind, page = b.logout(tokens[leaving]["id_token"])
                if leaving == A:   # not the last used account: Keycloak asks first
                    self.assert_page(kind, page, "logout-confirm.ftl")
                    self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))
                    kind, page = confirm_logout(b, page)
                self.assertEqual(kind, "callback", getattr(page, "id", page))
                self.assertEqual((live_sessions(leaving), live_sessions(staying)), (0, 1))
                # the service that used it shows the chooser, with the account greyed
                kind, page = b.authorize()
                self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1], B[1]]))
                self.assertTrue(account(page, leaving)["expired"])
                self.assertFalse(account(page, staying).get("expired"))

        reset_world(*USERS)
        b = self.two_accounts()
        self.log_out_all(b)
        self.assert_page(*b.authorize(), "login.ftl")   # no account and no SSO cookie left

    def test_leaving_cannot_be_forged(self):
        """Nobody else can log this browser's accounts out, and a made up account is no account."""
        other = Browser()
        log_in(other, D, SERVICE)
        foreign = logout_page(other).kc["scoutidLogoutAll"]
        b = self.two_accounts()
        action = logout_page(b).kc["scoutidLogoutAll"]["action"]
        for data in ({}, {"token": "forged"}, {"token": foreign["token"]}):
            kind, page = b.follow(action, data=data)
            self.assertEqual((kind, page.status), ("page", 400), data)
        # the right accounts and token, but not the browser it was given to
        own = logout_page(b).kc["scoutidLogoutAll"]
        elsewhere = copy_cookies(b, "SCOUTID_DEVICE")
        kind, page = elsewhere.follow(own["action"], data={"token": own["token"]})
        self.assertEqual((kind, page.status), ("page", 400))
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))

        _, page = b.authorize(prompt="select_account")
        kind, page = b.submit(page, {"selectedAccount": "forged"})
        self.assert_page(kind, page, "account-chooser.ftl")
        b.submit(page, {"action": "remove", "selectedAccount": "forged"})
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))

    def test_signed_out_accounts_stay_listed_and_log_in_again(self):
        """D35: the session ended, the account stays in the chooser with its name (and no member number); choosing it
        opens the password form."""
        mock("rename/forelder-b", {"first": "Förälder", "last": "A"})
        b = self.two_accounts()
        end_sessions(A)
        b.client = OTHER
        kind, page = b.authorize()
        self.assert_page(kind, page, "account-chooser.ftl")
        out, live = account(page, A), account(page, B)
        self.assertNotIn("memberNo", out, "a signed out card does not show the member number")
        self.assertTrue(out["expired"])
        self.assertTrue(out["displayName"], "the name is looked up on the server")
        self.assertEqual((live["memberNo"], bool(live.get("expired"))), (B[1], False))
        self.assertEqual(out["displayName"], live["displayName"])
        self.assertEqual(out["memberNoSuffix"], A[1][-3:], "namesakes are told apart")
        self.assertNotIn("memberNoSuffix", live)
        kind, page = b.submit(page, {"selectedAccount": out["key"]})
        self.assert_page(kind, page, "login.ftl")
        self.assertEqual(page.kc["login"]["username"], A[1], "member number prefilled")
        self.assert_member(b, password(b, page, A), A)
        _, page = b.authorize(prompt="select_account")
        self.assertEqual(nos(page), [A[1], B[1]], "no duplicate row")
        self.assertFalse(any(a.get("expired") for a in page.kc["accounts"]))

        # the only account: it can be chosen or removed
        b = Browser()
        log_in(b, A, SERVICE)
        end_sessions(A)
        kind, page = b.authorize()
        self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1]]))
        self.assertTrue(page.kc["accounts"][0]["expired"])
        kind, form = b.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]})
        self.assertEqual((kind, form.id, form.kc["login"]["username"]), ("page", "login.ftl", A[1]))
        self.assertIn("addAccountBackUrl", form.kc)
        _, page = b.authorize()
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": page.kc["accounts"][0]["key"]})
        self.assert_page(kind, page, "login.ftl")

        # another account can be added next to a signed out one
        b = Browser()
        log_in(b, A, SERVICE)
        end_sessions(A)
        _, page = b.authorize()
        _, page = b.submit(page, {"action": "add"})
        self.assertEqual((page.id, page.kc["login"].get("username")), ("login.ftl", None))
        self.assertEqual(password(b, page, B)[0], "callback")
        _, page = b.authorize(prompt="select_account")
        self.assertEqual(nos(page), [A[1], B[1]])

    def test_a_demand_for_a_new_login_gets_the_password_form(self):
        """A service that asks for a fresh login (prompt=login, max_age) is not answered by single sign-on."""
        b = Browser()
        first = b.tokens(log_in(b, A, SERVICE)[1])["id"]["auth_time"]
        time.sleep(2)
        kind, params = b.authorize(max_age=3600, login_hint=A[1])
        self.assertEqual((kind, b.tokens(params)["id"]["auth_time"]), ("callback", first), "silent sign-on")
        for demand in ({"prompt": "login"}, {"max_age": 1}):
            with self.subTest(**demand):
                kind, page = b.authorize(login_hint=A[1], **demand)
                self.assert_page(kind, page, "login.ftl")
        self.assertEqual(page.kc["login"]["username"], A[1])
        kind, params = password(b, page, A, remember=True)
        self.assertGreater(b.tokens(params)["id"]["auth_time"], first)

        # and after the chooser too
        log_in(b, B, SERVICE, prompt="select_account")
        time.sleep(2)
        b.client = OTHER
        kind, page = b.authorize(max_age=1)
        if page.id == "account-chooser.ftl":
            kind, page = b.submit(page, {"selectedAccount": account(page, A)["key"]})
            self.assertEqual(page.kc["login"]["username"], A[1])
        self.assert_page(kind, page, "login.ftl")

    def test_after_a_browser_restart_leaving_still_ends_the_sessions(self):
        """Sessions without remember-me are no longer used, but leaving still ends them."""
        b = self.two_accounts()
        b.jar.clear_session_cookies()
        _, page = b.authorize()
        _, page = b.submit(page, {"action": "manage"})
        b.submit(page, {"action": "remove", "selectedAccount": account(page, A)["key"]})
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 1))
        self.log_out_all(b)

    def test_a_forged_or_tampered_device_cookie_is_ignored(self):
        """The list of accounts comes from the cookie, so only a cookie ScoutID signed counts."""
        b = self.two_accounts()
        cookie = next(c for c in b.jar if c.name == "SCOUTID_DEVICE")
        head, payload, sig = cookie.value.split(".")
        cookie.value = ".".join([head, payload, sig[:-2] + ("AA" if not sig.endswith("AA") else "BB")])
        # Keycloak's own cookie still vouches for B (the last used account); that is all that is left
        _, page = b.authorize(prompt="select_account")
        self.assertEqual(page.id, "account-chooser.ftl")
        self.assertEqual([a["memberNo"] for a in page.kc["accounts"]], [B[1]])
        # without that cookie too there is nothing: the password form
        only_tampered = Browser(SERVICE)
        only_tampered.jar.set_cookie(cookie)
        self.assert_page(*only_tampered.authorize(), "login.ftl")

        genuine = Browser(SERVICE)
        log_in(genuine, A, SERVICE)
        device = next(c for c in genuine.jar if c.name == "SCOUTID_DEVICE")
        kid, payload, _ = device.value.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        self.assertEqual(claims["a"][0][0], kc_user(f"{A[1]}@scoutnet")["id"], "a real user and session")
        # control: these two cookies alone log in
        self.assertEqual(copy_cookies(genuine, "SCOUTID_DEVICE", "SCOUTID_BROWSER").authorize(prompt="none")[0], "callback")
        forged = base64.urlsafe_b64encode(bytes(32)).rstrip(b"=").decode()
        for value in (f"{kid}.{payload}.{forged}", "garbage", "a.b.c"):
            with self.subTest(value=value[:20]):
                b = copy_cookies(genuine, "SCOUTID_DEVICE", "SCOUTID_BROWSER")
                next(c for c in b.jar if c.name == "SCOUTID_DEVICE").value = value
                self.assert_page(*b.authorize(), "login.ftl")


class IdentityProviderHint(MultiAccountBase):
    """kc_idp_hint (Microsoft login in production), here with the fake BankID identity provider."""

    def test_the_hint_goes_to_the_identity_provider_and_logs_in(self):
        b = Browser()
        kind, page = b.authorize(kc_idp_hint="bankid")
        action = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page.body)
        self.assertTrue(action and "/realms/fake-bankid/" in action.group(1), (page.id, page.status))
        kind, params = b.follow(html.unescape(action.group(1)), data=dict(username=A[0], password=A[0]))
        self.assertEqual(kind, "callback")
        self.assertIn("code", params)
        kc_admin(f"users/{kc_user(A[0])['id']}", "DELETE")

    def test_the_hint_wins_over_a_signed_out_account(self):
        b = Browser()
        log_in(b, A, SERVICE)
        end_sessions(A)
        kind, page = b.authorize(kc_idp_hint="bankid")
        self.assertIn("/realms/fake-bankid/", page.body, page.id)

    def test_a_logged_in_account_is_offered_before_the_hint(self):
        b = Browser()
        log_in(b, A, SERVICE)
        kind, page = b.authorize(kc_idp_hint="bankid")
        self.assert_page(kind, page, "account-chooser.ftl")
        self.assert_member(b, b.submit(page, {"selectedAccount": account(page, A)["key"]}), A)
