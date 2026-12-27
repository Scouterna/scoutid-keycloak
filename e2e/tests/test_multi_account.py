"""Area: the one ScoutID login of every service. Several Scoutnet accounts in one browser, the account chooser,
kc_idp_hint and the guardian login scope.

No client (overlay/20-scoutid-test-config.yaml) has a flow override. Pages are read from the kcContext; the tests rely
only on the form field names of the page contract (`selectedAccount`, `action` = add | manage | done | remove),
not on markup.
"""
import base64
import copy
import html
import http.cookiejar
import json
import re
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from .lib import A, D, KC, OIDC, REDIRECT_BASE, Browser, kc_admin, kc_user, mock, reset_world, set_user_attribute

B = ("forelder-b", "9100002", "190001020002", "losenB")
SERVICE, OTHER, CONSENT = "e2e-client", "e2e-other-client", "e2e-consent-client"
BARE = "e2e-profile-email-client"  # only the profile and email scopes, so it may ask for no others
BARE_SCOPE = {"scope": "openid profile email"}
USERS = [f"{w[1]}@scoutnet" for w in (A, B, D)]


def live_sessions(who):
    """Number of Keycloak sessions the user has (admin API)."""
    user = kc_user(f"{who[1]}@scoutnet")
    return len(kc_admin(f"users/{user['id']}/sessions")) if user else 0


def account(page, who):
    """The chooser's card of `who`, by its key (the user id): a signed out card has no member number."""
    return next(a for a in page.kc["accounts"] if a["key"] == kc_user(f"{who[1]}@scoutnet")["id"])


def member_no(card):
    return kc_admin(f"users/{card['key']}")["attributes"]["scoutnet_member_no"][0]


def copy_cookies(source, *names):
    """A new browser holding only these cookies of `source`."""
    b = Browser(SERVICE)
    for c in source.jar:
        if c.name in names:
            b.jar.set_cookie(copy.copy(c))
    return b


def password(b, page, who, remember=False):
    form = {"username": who[1], "password": who[3]}
    if remember:
        form["rememberMe"] = "on"
    return b.submit(page, form)


def log_in(b, who, client, remember=False, **authorize_args):
    """Add `who` to the browser by the password form, through the chooser's "add" action if it is shown first."""
    b.client = client
    authorize_args.setdefault("prompt", "select_account")
    kind, page = b.authorize(**authorize_args)
    if kind == "page" and page.id == "account-chooser.ftl":
        kind, page = b.submit(page, {"action": "add"})
    assert kind == "page" and page.id == "login.ftl", (kind, getattr(page, "id", page))
    return password(b, page, who, remember)


def who_gets_in(b, client, **authorize_args):
    """The member number a silent login (prompt=none) to `client` ends in; fails if anything is shown."""
    b.client = client
    authorize_args.setdefault("prompt", "none")
    if authorize_args["prompt"] is None:
        del authorize_args["prompt"]
    kind, params = b.authorize(**(BARE_SCOPE if client == BARE else {}), **authorize_args)
    assert kind == "callback" and "code" in params, (client, kind, getattr(params, "id", params))
    return b.tokens(params)["id"]["scoutnet_member_no"]


def nos(page):
    """The member numbers of the accounts the chooser shows."""
    return sorted(member_no(a) for a in page.kc["accounts"])


def logout_page(b):
    """Keycloak's logout confirmation, shown for a logout without id_token_hint."""
    q = urllib.parse.urlencode({"client_id": b.client})
    kind, page = b.follow(f"{OIDC}/logout?{q}")
    assert kind == "page" and page.id == "logout-confirm.ftl", (kind, getattr(page, "id", page))
    return page


def confirm_logout(b, page):
    action = urllib.parse.urljoin(KC, page.kc["url"]["logoutConfirmAction"].replace("&amp;", "&"))
    return b.follow(action, data={"session_code": page.kc["logoutConfirm"]["code"], "confirmLogout": "on"}, stop=REDIRECT_BASE)


def sub_of(b, params):
    return b.tokens(params)["id"]["sub"]


def end_sessions(who):
    for s in kc_admin(f"users/{kc_user(f'{who[1]}@scoutnet')['id']}/sessions"):
        kc_admin(f"sessions/{s['id']}", "DELETE")


class MultiAccountBase(unittest.TestCase):
    def setUp(self):
        reset_world(*USERS)


class TwoAccounts(MultiAccountBase):
    def test_two_accounts_in_one_browser_and_the_chooser(self):
        b = Browser()
        kind, params = log_in(b, A, SERVICE)
        self.assertEqual(kind, "callback")
        sub_a = sub_of(b, params)

        kind, page = b.authorize(prompt="select_account")
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        self.assertEqual([a["memberNo"] for a in page.kc["accounts"]], [A[1]])
        kind, page = b.submit(page, {"action": "add"})
        self.assertEqual(page.id, "login.ftl")
        self.assertIn("addAccountBackUrl", page.kc, "the password form offers a way back to the chooser")
        kind, params = password(b, page, B)
        self.assertEqual(kind, "callback")
        t = b.tokens(params)
        self.assertNotEqual(t["id"]["sub"], sub_a)
        self.assertEqual(t["id"]["scoutnet_member_no"], B[1])

        # a service without a binding now has two accounts to choose from
        b.client = OTHER
        kind, page = b.authorize()
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        self.assertEqual(sorted(a["memberNo"] for a in page.kc["accounts"]), [A[1], B[1]])
        self.assertFalse(page.kc["removeMode"])
        self.assertFalse(any(a.get("expired") for a in page.kc["accounts"]))
        kind, params = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual((kind, sub_of(b, params)), ("callback", sub_a))

    def test_each_client_keeps_its_own_binding(self):
        b = Browser()
        _, params = log_in(b, A, SERVICE)
        sub_a = sub_of(b, params)
        _, params = log_in(b, B, SERVICE, prompt="select_account")
        sub_b = sub_of(b, params)
        b.client = OTHER
        _, page = b.authorize()
        b.submit(page, {"selectedAccount": account(page, A)["key"]})

        for client, expected in ((SERVICE, sub_b), (OTHER, sub_a)):
            b.client = client
            kind, params = b.authorize(prompt="none")
            self.assertEqual((kind, sub_of(b, params)), ("callback", expected), client)

    def test_tokens_describe_the_chosen_account_and_say_self(self):
        for client in (SERVICE, OTHER, BARE):
            t = Browser(client).login_tokens(A, **(BARE_SCOPE if client == BARE else {}))
            self.assertEqual(t["id"]["scoutnet_member_no"], A[1])
            self.assertTrue(t["id"]["sub"])
            self.assertEqual(t["id"]["scoutid_relation"], "self", client)
            self.assertEqual(t["at"]["scoutid_relation"], "self")
            self.assertNotIn("act", t["id"], "no delegation in phase 1")

    def test_keycloak_keeps_other_sessions(self):
        """CANARY for design decision D30 (docs/multi-account.md). Keycloak's AuthenticationManager deletes the session
        named by KEYCLOAK_IDENTITY after every login; ScoutidCookieProvider hides that cookie from it. If a Keycloak
        upgrade changes this, the first account's session disappears and this test fails: re-evaluate the workaround."""
        b = Browser()
        log_in(b, A, SERVICE)
        self.assertEqual(live_sessions(A), 1)
        log_in(b, B, SERVICE, prompt="select_account")
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1), "adding B must not end A's session")
        # choosing A again for another client does not end B's either
        b.client = OTHER
        _, page = b.authorize()
        b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))

    def test_a_second_login_of_the_same_account_reuses_its_session(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, A, OTHER)
        self.assertEqual(live_sessions(A), 1)


    def test_a_service_remembers_its_account_for_silent_requests(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        b.client = OTHER
        _, page = b.authorize()
        b.submit(page, {"selectedAccount": account(page, A)["key"]})
        for _ in range(2):
            self.assertEqual(who_gets_in(b, OTHER), A[1])
            self.assertEqual(who_gets_in(b, SERVICE), B[1])


class OneAccount(MultiAccountBase):
    def test_one_account_is_offered_in_the_chooser_and_used_silently(self):
        b = Browser()
        log_in(b, A, SERVICE)
        for client in (SERVICE, OTHER, BARE):
            b.client = client
            kind, page = b.authorize(**(BARE_SCOPE if client == BARE else {}))
            self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1]]), client)
            kind, params = b.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]})
            self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]), client)
            self.assertEqual(who_gets_in(b, client), A[1], client)
        self.assertEqual(live_sessions(A), 1)

    def test_a_login_without_the_device_cookie_is_adopted(self):
        """D19: a session from before this flow (only Keycloak's cookies) keeps its login."""
        b = Browser()
        log_in(b, A, SERVICE)
        for c in [c for c in b.jar if c.name == "SCOUTID_DEVICE"]:
            b.jar.clear(c.domain, c.path, c.name)
        b.client = OTHER   # no binding, so the hinted account is offered, not used
        kind, page = b.authorize(login_hint=A[1])
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        kind, params = b.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]})
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], A[1])
        self.assertIn("SCOUTID_DEVICE", b.cookie_names())
        self.assertEqual(live_sessions(A), 1)

    def test_no_account_goes_straight_to_the_password_form(self):
        for prompt in (None, "select_account"):
            kind, page = Browser(SERVICE).authorize(**({"prompt": prompt} if prompt else {}))
            self.assertEqual((kind, page.id), ("page", "login.ftl"), prompt)

    def test_prompt_login_always_asks_for_the_password(self):
        b = Browser()
        log_in(b, A, SERVICE)
        kind, page = b.authorize(prompt="login")
        self.assertEqual((kind, page.id), ("page", "login.ftl"))


class Prompts(MultiAccountBase):
    def two_accounts(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        return b

    def test_select_account_shows_the_chooser_even_with_a_binding(self):
        b = self.two_accounts()
        kind, page = b.authorize(prompt="select_account")
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        self.assertEqual(len(page.kc["accounts"]), 2)
        # choosing updates the binding
        kind, params = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], A[1])
        kind, params = b.authorize(prompt="none")
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], A[1])

    def test_prompt_none_uses_the_binding(self):
        b = self.two_accounts()
        kind, params = b.authorize(prompt="none")
        self.assertEqual(kind, "callback")
        self.assertIn("code", params)
        self.assertEqual(b.tokens(params)["id"]["scoutnet_member_no"], B[1])

    def test_prompt_none_is_ambiguous_without_a_binding(self):
        b = self.two_accounts()
        b.client = OTHER
        kind, params = b.authorize(prompt="none")
        self.assertEqual(kind, "callback")
        self.assertEqual(params.get("error"), "account_selection_required")
        self.assertNotIn("code", params)
        self.assertIn("state", params)

    def test_prompt_none_without_any_account_is_login_required(self):
        kind, params = Browser(SERVICE).authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"))

    def test_login_hint_is_silent_only_for_the_account_of_the_service(self):
        b = self.two_accounts()
        self.assertEqual(who_gets_in(b, SERVICE, prompt=None, login_hint=B[1]), B[1])
        kind, page = b.authorize(login_hint=A[1])
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        self.assertEqual(member_no(page.kc["accounts"][0]), A[1], "the hinted account comes first")

    def test_login_hint_with_select_account_still_shows_the_chooser(self):
        b = self.two_accounts()
        kind, page = b.authorize(login_hint=A[1], prompt="select_account")
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))


class Leaving(MultiAccountBase):
    def two_accounts(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        return b

    def remove_mode(self, b):
        _, page = b.authorize(prompt="select_account")
        kind, page = b.submit(page, {"action": "manage"})
        self.assertEqual((kind, page.id, page.kc["removeMode"]), ("page", "account-chooser.ftl", True))
        return page

    def test_remove_mode_removes_one_account_and_keeps_the_other(self):
        b = self.two_accounts()
        page = self.remove_mode(b)
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": account(page, A)["key"]})
        self.assertEqual((page.id, page.kc["removeMode"], nos(page)), ("account-chooser.ftl", True, [B[1]]))
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 1))
        # "Klar" shows the chooser again, it does not log anyone in
        kind, page = b.submit(page, {"action": "done"})
        self.assertEqual((kind, page.id, page.kc["removeMode"]), ("page", "account-chooser.ftl", False))
        # the removed account is gone from this device; B still logs in silently
        self.assertEqual(who_gets_in(b, SERVICE), B[1])

    def test_removing_the_last_account_leads_to_the_password_form(self):
        b = Browser()
        log_in(b, A, SERVICE)
        page = self.remove_mode(b)
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": page.kc["accounts"][0]["key"]})
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertEqual(live_sessions(A), 0)

    def test_logging_out_of_one_account_ends_only_its_session_and_keeps_it_in_the_list(self):
        """RP-initiated logout, of the last used account and of another one."""
        for leaving, staying in ((B, A), (A, B)):
            with self.subTest(leaving=leaving[0]):
                reset_world(*USERS)
                b = Browser()
                tokens = {A: b.tokens(log_in(b, A, SERVICE)[1])}
                b.client = OTHER
                tokens[B] = b.tokens(log_in(b, B, OTHER)[1])
                b.client = SERVICE if leaving == A else OTHER
                kind, page = b.logout(tokens[leaving]["id_token"])
                if leaving == A:  # not the last used account: Keycloak asks first
                    self.assertEqual((kind, page.id), ("page", "logout-confirm.ftl"))
                    self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))
                    kind, page = confirm_logout(b, page)
                self.assertEqual(kind, "callback", getattr(page, "id", page))
                self.assertEqual((live_sessions(leaving), live_sessions(staying)), (0, 1))

                # the service that used it shows the chooser, with the account greyed
                kind, page = b.authorize()
                self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1], B[1]]))
                self.assertTrue(account(page, leaving)["expired"])
                self.assertFalse(account(page, staying).get("expired"))

    def test_log_out_all_accounts_from_the_logout_page(self):
        b = self.two_accounts()
        offer = logout_page(b).kc["scoutidLogoutAll"]
        kind, page = b.follow(offer["action"], data={"token": offer["token"], "client_id": SERVICE})
        self.assertEqual((kind, page.id, page.status), ("page", "signed-out.ftl", 200))
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 0))
        kind, page = b.authorize()
        self.assertEqual((kind, page.id), ("page", "login.ftl"), "no account and no SSO cookie left")

    def test_log_out_all_needs_the_token_of_this_browser(self):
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

    def test_a_forged_selection_is_not_an_account(self):
        b = self.two_accounts()
        _, page = b.authorize(prompt="select_account")
        kind, page = b.submit(page, {"selectedAccount": "forged"})
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": "forged"})
        self.assertEqual((live_sessions(A), live_sessions(B)), (1, 1))


class Expired(MultiAccountBase):
    def test_an_expired_account_stays_greyed_and_logs_in_again_prefilled(self):
        """D35: the session ended, the account stays in the chooser with its name; choosing it opens the password form."""
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        end_sessions(A)

        b.client = OTHER
        kind, page = b.authorize()
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        by_no = {member_no(a): a for a in page.kc["accounts"]}
        self.assertEqual(set(by_no[A[1]]), {"key", "displayName", "expired"}, "a signed out card shows the name only")
        self.assertEqual(by_no[B[1]]["memberNo"], B[1])
        self.assertTrue(by_no[A[1]]["expired"])
        self.assertTrue(by_no[A[1]]["displayName"], "the name is looked up on the server")
        self.assertFalse(by_no[B[1]].get("expired"))

        kind, page = b.submit(page, {"selectedAccount": by_no[A[1]]["key"]})
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertEqual(page.kc["login"]["username"], A[1], "member number prefilled")
        kind, params = password(b, page, A)
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

        _, page = b.authorize(prompt="select_account")
        self.assertEqual(nos(page), [A[1], B[1]], "no duplicate row")
        self.assertFalse(any(a.get("expired") for a in page.kc["accounts"]))

    def test_accounts_with_the_same_name_are_told_apart_when_signed_out(self):
        mock("rename/forelder-b", {"first": "Förälder", "last": "A"})
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        end_sessions(A)

        b.client = OTHER
        _, page = b.authorize()
        self.assertEqual(account(page, A)["displayName"], account(page, B)["displayName"])
        self.assertEqual(account(page, A)["memberNoSuffix"], A[1][-3:])
        self.assertNotIn("memberNo", account(page, A))
        self.assertNotIn("memberNoSuffix", account(page, B), "a live card shows the whole number")

    def test_the_only_account_expired_is_shown_greyed_and_logs_in_again_prefilled(self):
        b = Browser()
        log_in(b, A, SERVICE)
        end_sessions(A)
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"))
        kind, page = b.authorize()
        self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1]]))
        self.assertTrue(page.kc["accounts"][0]["expired"])
        kind, page = b.submit(page, {"selectedAccount": page.kc["accounts"][0]["key"]})
        self.assertEqual((kind, page.id, page.kc["login"]["username"]), ("page", "login.ftl", A[1]))
        self.assertIn("addAccountBackUrl", page.kc)
        kind, params = password(b, page, A)
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

    def test_another_account_can_be_added_next_to_a_signed_out_one(self):
        b = Browser()
        log_in(b, A, SERVICE)
        end_sessions(A)
        _, page = b.authorize()
        kind, page = b.submit(page, {"action": "add"})
        self.assertEqual((page.id, page.kc["login"].get("username")), ("login.ftl", None))
        self.assertEqual(password(b, page, B)[0], "callback")
        _, page = b.authorize(prompt="select_account")
        self.assertEqual(nos(page), [A[1], B[1]])

    def test_an_expired_account_can_be_removed(self):
        b = Browser()
        log_in(b, A, SERVICE)
        end_sessions(A)
        _, page = b.authorize()
        kind, page = b.submit(page, {"action": "remove", "selectedAccount": page.kc["accounts"][0]["key"]})
        self.assertEqual((kind, page.id), ("page", "login.ftl"))


class RememberMe(MultiAccountBase):
    def device_cookie_days(self, b):
        cookie = next(c for c in b.jar if c.name == "SCOUTID_DEVICE")
        self.assertTrue(cookie.has_nonstandard_attr("HttpOnly"))
        return round((cookie.expires - time.time()) / 86400)

    def test_remember_me_works_in_the_chooser_flows(self):
        b = Browser()
        log_in(b, A, SERVICE, remember=True)
        self.assertEqual(self.device_cookie_days(b), 90)
        kind, params = b.authorize(prompt="none")
        self.assertEqual(kind, "callback")
        self.assertEqual(sum(p["persistentTokens"] for p in mock("state")["people"]), 1)
        b.jar.clear_session_cookies()  # the browser is closed and opened again
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

    def test_without_remember_me_the_accounts_stay_listed_but_signed_out_after_a_browser_restart(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        self.assertEqual(self.device_cookie_days(b), 90, "the list does not depend on remember-me")
        b.jar.clear_session_cookies()  # the browser is closed and opened again
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"))
        _, page = b.authorize()
        self.assertEqual((page.id, nos(page)), ("account-chooser.ftl", [A[1], B[1]]))
        self.assertEqual([a["expired"] for a in page.kc["accounts"]], [True, True])
        _, page = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual((page.id, page.kc["login"]["username"]), ("login.ftl", A[1]))

    def test_unticking_remember_me_is_honoured(self):
        b = Browser()
        log_in(b, A, SERVICE, remember=True)
        kind, page = b.authorize(prompt="login")
        self.assertEqual(password(b, page, A)[0], "callback")
        self.assertEqual(live_sessions(A), 1, "the remembered session ended")
        b.jar.clear_session_cookies()
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "login_required"))

    def test_a_rejected_stored_token_falls_back_to_the_password_form_prefilled(self):
        b = Browser()
        log_in(b, A, SERVICE, remember=True)
        mock("revoke-tokens/forelder-a")
        set_user_attribute(kc_user(f"{A[1]}@scoutnet"), "scoutnet_last_fetch", "0")
        kind, page = b.authorize(login_hint=A[1])
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertEqual(page.kc["login"]["username"], A[1])
        kind, _ = password(b, page, A, remember=True)
        self.assertEqual(kind, "callback")
        self.assertEqual(live_sessions(A), 1, "the password login reuses the account's session")


class Tampering(MultiAccountBase):
    def test_a_tampered_device_cookie_is_ignored(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        cookie = next(c for c in b.jar if c.name == "SCOUTID_DEVICE")
        head, payload, sig = cookie.value.split(".")
        cookie.value = ".".join([head, payload, sig[:-2] + ("AA" if not sig.endswith("AA") else "BB")])

        # Keycloak's own cookie still vouches for B (the last used account); that is all that is left
        _, page = b.authorize(prompt="select_account")
        self.assertEqual(page.id, "account-chooser.ftl")
        self.assertEqual([a["memberNo"] for a in page.kc["accounts"]], [B[1]])

        # without that cookie too there is nothing: the password form
        for name in ("KEYCLOAK_IDENTITY", "KEYCLOAK_SESSION"):
            for c in [c for c in b.jar if c.name == name]:
                b.jar.clear(c.domain, c.path, c.name)
        b2 = Browser(SERVICE)
        b2.jar.set_cookie(cookie)
        kind, page = b2.authorize()
        self.assertEqual((kind, page.id), ("page", "login.ftl"))

    def test_a_cookie_that_was_not_signed_by_us_is_ignored(self):
        genuine = Browser(SERVICE)
        log_in(genuine, A, SERVICE)
        device = next(c for c in genuine.jar if c.name == "SCOUTID_DEVICE")
        kid, payload, _ = device.value.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        self.assertEqual(claims["a"][0][0], kc_user(f"{A[1]}@scoutnet")["id"], "a real user and session")
        # control: these two cookies alone log in
        b = copy_cookies(genuine, "SCOUTID_DEVICE", "SCOUTID_BROWSER")
        self.assertEqual(b.authorize(prompt="none")[0], "callback")
        forged = base64.urlsafe_b64encode(bytes(32)).rstrip(b"=").decode()
        for value in (f"{kid}.{payload}.{forged}", "garbage", "a.b.c"):
            b = copy_cookies(genuine, "SCOUTID_DEVICE", "SCOUTID_BROWSER")
            next(c for c in b.jar if c.name == "SCOUTID_DEVICE").value = value
            kind, page = b.authorize()
            self.assertEqual((kind, getattr(page, "id", page)), ("page", "login.ftl"), value)


class OneLoginForEveryService(MultiAccountBase):
    def test_every_client_uses_the_realm_flow_without_an_override(self):
        self.assertEqual(kc_admin("")["browserFlow"], "ScoutID login")
        flows = {f["alias"] for f in kc_admin("authentication/flows")}
        self.assertFalse(flows & {"ScoutID browser login", "ScoutID self only", "ScoutID account chooser"}, flows)
        overridden = [c["clientId"] for c in kc_admin("clients") if c.get("authenticationFlowBindingOverrides")]
        self.assertEqual(overridden, ["security-admin-console"])

    def test_a_single_account_behaves_like_single_sign_on(self):
        b = Browser()
        t = b.login_tokens(A, remember=True)
        self.assertEqual(t["id"]["scoutid_relation"], "self")
        self.assertEqual(who_gets_in(b, SERVICE), A[1])
        b.logout(t["id_token"])
        kind, page = b.authorize()
        self.assertEqual((kind, page.id, page.kc["accounts"][0]["expired"]), ("page", "account-chooser.ftl", True))
        kind, page = Browser().authorize()
        self.assertEqual(page.id, "login.ftl")

    def test_wrong_password_is_refused(self):
        b = Browser()
        kind, page = b.authorize()
        kind, page = b.submit(page, {"username": A[1], "password": "wrong"})
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertTrue(page.error)

    def test_the_guardian_scope_exists_and_no_service_has_it_by_default(self):
        scope = "scoutid-guardian-login"
        self.assertIn(scope, [s["name"] for s in kc_admin("client-scopes")])
        self.assertNotIn(scope, [s["name"] for s in kc_admin("default-default-client-scopes")])

    def test_no_guardian_options_anywhere(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, D, SERVICE)
        for client in (SERVICE, OTHER):
            b.client = client
            _, page = b.authorize(prompt="select_account")
            self.assertEqual(set(page.kc["accounts"][0]) - {"memberNo", "primaryGroup"}, {"key", "displayName", "expired"}, client)
            for field in ("canAddChild", "mode", "singleAccount", "alwaysUse"):
                self.assertNotIn(field, page.kc, client)


class NewAuthentication(MultiAccountBase):
    """A request that demands a new authentication gets the password form, not the account."""

    def test_max_age_asks_for_the_password_of_the_chosen_account(self):
        b = Browser()
        first = b.tokens(log_in(b, A, SERVICE)[1])["id"]["auth_time"]
        time.sleep(2)
        kind, params = b.authorize(max_age=3600, login_hint=A[1])
        self.assertEqual((kind, b.tokens(params)["id"]["auth_time"]), ("callback", first), "silent sign-on")
        kind, page = b.authorize(max_age=1, login_hint=A[1])
        self.assertEqual((kind, getattr(page, "id", page)), ("page", "login.ftl"))
        self.assertEqual(page.kc["login"]["username"], A[1])
        kind, params = password(b, page, A)
        self.assertGreater(b.tokens(params)["id"]["auth_time"], first)

    def test_max_age_applies_after_the_chooser_too(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        time.sleep(2)
        b.client = OTHER
        kind, page = b.authorize(max_age=1)
        if page.id == "account-chooser.ftl":
            kind, page = b.submit(page, {"selectedAccount": account(page, A)["key"]})
            self.assertEqual(page.kc["login"]["username"], A[1])
        self.assertEqual((kind, page.id), ("page", "login.ftl"))


class UnfinishedLogin(MultiAccountBase):
    def test_a_login_that_declined_consent_leaves_no_usable_account(self):
        b = Browser(CONSENT)
        b.consent = "cancel"
        kind, params = log_in(b, A, CONSENT)
        self.assertEqual((kind, params.get("error")), ("callback", "access_denied"))
        for client in (CONSENT, SERVICE):  # SERVICE asks for nothing, and still needs the password
            b.client = client
            kind, params = b.authorize(prompt="none")
            self.assertEqual((kind, params.get("error")), ("callback", "login_required"), client)
            kind, page = b.authorize()
            self.assertEqual(kind, "page", client)
            if page.id == "account-chooser.ftl":
                self.assertTrue(account(page, A)["expired"])
            else:
                self.assertEqual(page.id, "login.ftl")


class AfterABrowserRestart(MultiAccountBase):
    """Sessions without remember-me are no longer used, but leaving still ends them."""

    def restarted(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        b.jar.clear_session_cookies()
        return b

    def test_log_out_all_accounts_ends_them(self):
        b = self.restarted()
        offer = logout_page(b).kc["scoutidLogoutAll"]
        kind, page = b.follow(offer["action"], data={"token": offer["token"], "client_id": SERVICE})
        self.assertEqual((page.id, page.status), ("signed-out.ftl", 200))
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 0))

    def test_removing_an_account_ends_its_session(self):
        b = self.restarted()
        _, page = b.authorize()
        _, page = b.submit(page, {"action": "manage"})
        b.submit(page, {"action": "remove", "selectedAccount": account(page, A)["key"]})
        self.assertEqual((live_sessions(A), live_sessions(B)), (0, 1))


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
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))
        kind, params = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))


class LoginHint(MultiAccountBase):
    """A hint naming a live account attaches silently: the service said which account it means. With prompt=none only
    the bound account (or the only one of a service without binding), and nothing else may depend on the hint."""
    UNKNOWN = "9100999"

    def two_accounts(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")  # SERVICE is now bound to B, OTHER to nothing
        return b

    def test_a_hint_to_the_bound_account_is_silent(self):
        b = self.two_accounts()
        for hint in (B[1], f"{B[1]}@scoutnet"):
            kind, params = b.authorize(login_hint=hint)
            self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", B[1]), hint)

    def test_a_hint_to_another_account_on_a_device_with_one_shows_the_chooser(self):
        b = Browser()
        log_in(b, A, SERVICE)
        kind, page = b.authorize(login_hint=B[1])
        self.assertEqual((kind, page.id, nos(page)), ("page", "account-chooser.ftl", [A[1]]))
        kind, page = b.submit(page, {"action": "add"})
        self.assertEqual(page.id, "login.ftl")

    def test_a_hint_to_the_only_live_account_of_an_unbound_service_is_silent(self):
        b = Browser()
        log_in(b, A, SERVICE)
        b.client = OTHER
        kind, params = b.authorize(login_hint=A[1])
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

    def test_a_hint_to_a_live_account_is_silent_whatever_the_binding(self):
        b = self.two_accounts()
        for client in (SERVICE, OTHER):
            b.client = client
            kind, params = b.authorize(login_hint=A[1])
            self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]), client)

    def test_the_email_address_is_not_a_hint(self):
        b = self.two_accounts()
        kind, page = b.authorize(login_hint="forelder.b@example.test")
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))

    def test_a_hint_to_an_expired_account_opens_the_password_form_for_it(self):
        b = self.two_accounts()
        end_sessions(A)
        b.client = OTHER
        kind, page = b.authorize(login_hint=A[1])
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertEqual(page.kc["login"]["username"], A[1])
        kind, params = password(b, page, A)
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

    def test_prompt_none_with_a_hint_gives_nothing_away_and_no_tokens(self):
        """SERVICE is bound to B. A hint to A (on the device), to an unknown member or to an email: the same answer."""
        b = self.two_accounts()
        answers = set()
        for hint in (A[1], self.UNKNOWN, "forelder.a@example.test"):
            kind, params = b.authorize(prompt="none", login_hint=hint)
            self.assertEqual(kind, "callback", hint)
            self.assertNotIn("code", params, hint)
            answers.add((params.get("error"), params.get("error_description")))
        self.assertEqual(answers, {("account_selection_required", "Multiple accounts available; user must choose")})

    def test_prompt_none_with_a_hint_and_no_live_account_is_login_required_whatever_it_names(self):
        b = self.two_accounts()
        end_sessions(A)
        end_sessions(B)
        for hint in (A[1], self.UNKNOWN):
            kind, params = b.authorize(prompt="none", login_hint=hint)
            self.assertEqual((kind, params.get("error")), ("callback", "login_required"), hint)

    def test_account_selection_required_carries_the_issuer_and_is_an_event(self):
        b = self.two_accounts()
        b.client = OTHER
        config = kc_admin("events/config")
        kc_admin("events/config", "PUT", {**config, "eventsEnabled": True, "enabledEventTypes": ["LOGIN_ERROR"]})
        try:
            kind, params = b.authorize(prompt="none")
            self.assertEqual(params.get("error"), "account_selection_required")
            self.assertEqual(params.get("iss"), f"{KC}/realms/scoutid", "RFC 9207")
            events = kc_admin("events?type=LOGIN_ERROR&client=" + OTHER)
            self.assertIn("account_selection_required", [e.get("error") for e in events])
        finally:
            kc_admin("events/config", "PUT", config)
            kc_admin("events", "DELETE")


class DeviceCookie(MultiAccountBase):
    def test_the_cookie_is_same_site_none_so_silent_cross_site_requests_carry_it(self):
        """In a secure context (https, and http://localhost) like Keycloak's own identity cookie."""
        b = Browser()
        log_in(b, A, SERVICE)
        device = next(c for c in b.jar if c.name == "SCOUTID_DEVICE")
        identity = next(c for c in b.jar if c.name == "KEYCLOAK_IDENTITY")
        self.assertEqual(device.get_nonstandard_attr("SameSite"), "None")
        self.assertEqual(device.get_nonstandard_attr("SameSite"), identity.get_nonstandard_attr("SameSite"))
        self.assertTrue(device.secure)
        self.assertTrue(device.has_nonstandard_attr("HttpOnly"))

    def test_one_set_cookie_per_response(self):
        b = Browser()
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE, prompt="select_account")
        b.client = OTHER
        _, page = b.authorize()
        b.submit(page, {"selectedAccount": account(page, A)["key"]})
        _, page = b.authorize(prompt="select_account")
        b.submit(page, {"action": "remove", "selectedAccount": account(page, A)["key"]})
        device = [[c for c in headers if c.startswith("SCOUTID_DEVICE=")] for headers in b.set_cookies]
        self.assertTrue(any(device), "the cookie was written")
        self.assertTrue(all(len(c) <= 1 for c in device), device)

    def test_a_silent_request_gets_the_bound_account_not_the_last_used(self):
        """Keycloak's own cookie names the last used account (B); the device cookie says OTHER is bound to A."""
        b = Browser()
        log_in(b, A, OTHER)
        log_in(b, B, SERVICE)
        b.client = OTHER
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]))

    def test_a_service_whose_binding_is_gone_is_never_given_the_only_live_account(self):
        """OTHER is bound to A, whose session has ended; B (the last used account) is the only live one. B is not OTHER's account."""
        b = Browser()
        log_in(b, A, OTHER)
        log_in(b, B, SERVICE)
        end_sessions(A)
        b.client = OTHER
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, params.get("error")), ("callback", "account_selection_required"))
        kind, page = b.authorize()
        self.assertEqual((kind, page.id), ("page", "account-chooser.ftl"))

    def test_without_the_device_cookie_the_identity_session_is_adopted_for_a_service_without_binding_information(self):
        """Documented limit (docs/multi-account.md): with no device cookie there is no binding information at all, so the
        session of KEYCLOAK_IDENTITY (the last used account, which Keycloak's own login would also give) is adopted."""
        b = Browser()
        log_in(b, B, OTHER)  # B has consented to OTHER, or prompt=none could not answer with tokens
        log_in(b, A, OTHER, prompt="select_account")  # OTHER is now bound to A
        log_in(b, B, SERVICE, prompt="select_account")  # B is the last used account
        b.client = OTHER
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", A[1]), "the binding, while there is one")
        log_in(b, B, SERVICE, prompt="select_account")  # B is the last used account again
        for c in [c for c in b.jar if c.name == "SCOUTID_DEVICE"]:
            b.jar.clear(c.domain, c.path, c.name)
        b.client = OTHER
        kind, params = b.authorize(prompt="none")
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", B[1]))


class VersionEndpoint(unittest.TestCase):
    def test_the_version_and_nothing_else(self):
        with urllib.request.urlopen(f"{KC}/realms/scoutid/scoutid/version") as r:
            self.assertEqual(r.status, 200)
            self.assertIn("application/json", r.headers["Content-Type"])
            body = json.load(r)
        self.assertEqual(list(body), ["version"])
        self.assertTrue(body["version"], "set from the release tag by the image; 'unknown' without")

    def test_an_unknown_realm_has_none(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{KC}/realms/nope/scoutid/version")
        self.assertEqual(e.exception.code, 404)


class Consent(MultiAccountBase):
    """Consent is per user: the chooser flow must still reach Keycloak's consent step after the account is chosen."""

    def grant(self, b, page):
        self.assertEqual(page.id, "login-oauth-grant.ftl")
        action = urllib.parse.urljoin(KC, page.kc["url"]["oauthAction"].replace("&amp;", "&"))
        return b.follow(action, data={"code": page.kc["oauth"]["code"], "accept": "Yes"})

    def test_each_chosen_account_is_asked_once(self):
        b = Browser()
        b.consent = None  # this test is about the consent page; Browser accepts it by default
        kind, page = log_in(b, A, CONSENT)
        self.assertEqual(kind, "page")
        self.assertEqual(page.kc["scoutidAccount"], {"displayName": "Förälder A", "memberNo": A[1]}, "the page says who consents")
        kind, params = self.grant(b, page)
        self.assertEqual(kind, "callback")
        kind, _ = b.authorize(prompt="none")
        self.assertEqual(kind, "callback", "same account again: no consent")
        kind, page = log_in(b, B, CONSENT, prompt="select_account")
        self.assertEqual(kind, "page", "second account: asked for its own consent")
        self.assertEqual(page.kc["scoutidAccount"], {"displayName": "Förälder B", "memberNo": B[1]})
        kind, params = self.grant(b, page)
        self.assertEqual((kind, b.tokens(params)["id"]["scoutnet_member_no"]), ("callback", B[1]))
        _, page = b.authorize(prompt="select_account")
        kind, _ = b.submit(page, {"selectedAccount": account(page, A)["key"]})
        self.assertEqual(kind, "callback", "first account chosen again: consent already given")


if __name__ == "__main__":
    unittest.main()
