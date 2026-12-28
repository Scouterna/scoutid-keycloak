"""Area: the stored Scoutnet token is encrypted in the database (provider README, "Stored Scoutnet tokens").

The tests read and write the `credential` table with psql, and restart Keycloak with other keys.
"""
import time, unittest

from .lib import (A, D, Browser, container, docker, kc_user, keycloak_logs, mock, reset_world, restart_keycloak,
                  set_stored_token, set_user_attribute, sql, stored_tokens)

USER_A, USER_D = f"{A[1]}@scoutnet", f"{D[1]}@scoutnet"
NEW_KEY = "e2e-rotated-token-key-not-for-production-9876543210"
OLD_KEY = "e2e-token-key-not-for-production-0123456789"   # the default in compose.yaml


def make_fetch_due(username=USER_A):
    set_user_attribute(kc_user(username), "scoutnet_last_fetch", "0")


def fetches():
    return mock("state")["profileFetches"]


def kid(value):
    version, key_id, _ = value.split(".")
    assert version == "v1", "not an encrypted value"
    return key_id


class TokenTest(unittest.TestCase):
    def setUp(self):
        reset_world(USER_A, USER_D)

    def login(self, who=A):
        """A password login with remember-me: the browser and its tokens."""
        browser = Browser()
        return browser, browser.login_tokens(who, remember=True)

    def relogin(self, browser, username=USER_A):
        """A login request naming the account: silent unless its data needs the password."""
        return browser.authorize(login_hint=username.split("@")[0])

    def assert_silent_login_fetches(self, browser, username=USER_A):
        make_fetch_due(username)
        before = fetches()
        kind, res = self.relogin(browser, username)
        self.assertEqual(kind, "callback", getattr(res, "id", res))
        self.assertEqual(fetches(), before + 1)

    def assert_no_key_behaviour(self, browser, tokens, username=USER_A):
        """What a member with no usable token gets: invalid_grant on refresh, the password form at login."""
        make_fetch_due(username)
        before = fetches()
        status, body = browser.refresh(tokens)
        self.assertEqual((status, body.get("error")), (400, "invalid_grant"), body)
        kind, page = self.relogin(browser, username)
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertEqual(fetches(), before, "Scoutnet was not asked")


class AtRest(TokenTest):
    def test_database_dump_and_export_contain_no_token(self):
        browser, _ = self.login()
        self.login(D)
        self.assert_silent_login_fetches(browser)
        issued = mock("issued-tokens")
        self.assertEqual(len(issued), 2, "one per login")
        [value] = stored_tokens(USER_A)

        dump = docker("exec", container("postgres"), "pg_dump", "-U", "keycloak", "keycloak")
        keycloak = container("keycloak")
        # a second Keycloak process beside the server, so it needs another management port
        docker("exec", "-e", "KC_HTTP_MANAGEMENT_PORT=19000", keycloak, "/opt/keycloak/bin/kc.sh", "export", "--optimized", "--realm", "scoutid",
               "--users", "same_file", "--dir", "/tmp/e2e-export")
        export = docker("exec", keycloak, "sh", "-c", "cat /tmp/e2e-export/*.json && rm -r /tmp/e2e-export")

        for what, text in (("database dump", dump), ("export", export)):
            self.assertIn(value, text, f"the {what} holds the stored value")
            self.assertEqual([i for i, token in enumerate(issued) if token in text], [], f"tokens in the {what}")

    def test_a_value_copied_to_another_user_is_not_used(self):
        self.login()
        other, tokens = self.login(D)
        [value] = stored_tokens(USER_A)
        set_stored_token(USER_D, value)
        self.assert_no_key_behaviour(other, tokens, USER_D)
        self.assertEqual(stored_tokens(USER_D), [value], "not deleted: it may be a key that is missing")

    def test_a_clear_text_token_is_encrypted_when_used(self):
        browser, _ = self.login()
        clear = mock("issued-tokens")[-1]   # as an earlier release stored it
        set_stored_token(USER_A, clear)
        self.assert_silent_login_fetches(browser)
        [value] = stored_tokens(USER_A)
        kid(value)
        self.assertNotIn(clear, value)


class Refused(TokenTest):
    def test_a_revoked_token_is_deleted_at_login(self):
        browser, _ = self.login()
        mock("revoke-tokens/forelder-a")
        make_fetch_due()
        kind, page = self.relogin(browser)
        self.assertEqual((kind, page.id), ("page", "login.ftl"))
        self.assertEqual(stored_tokens(USER_A), [])

    def test_a_revoked_token_is_deleted_at_refresh(self):
        browser, tokens = self.login()
        mock("revoke-tokens/forelder-a")
        make_fetch_due()
        self.assertEqual(browser.refresh(tokens)[0], 400)
        self.assertEqual(stored_tokens(USER_A), [])

    def test_another_refusal_keeps_the_token(self):
        """Refused without Scoutnet's error body, as by a proxy or a wrong SCOUTNET_BASE_URL: the key may be fine."""
        browser, tokens = self.login()
        value = stored_tokens(USER_A)
        for status in (401, 403, 404):
            with self.subTest(status=status):
                mock("outage", {"enabled": True, "status": status})
                make_fetch_due()
                self.assertEqual(browser.refresh(tokens)[0], 400)
                kind, page = self.relogin(browser)
                self.assertEqual((kind, page.id), ("page", "login.ftl"))
                self.assertEqual(stored_tokens(USER_A), value)

    def test_an_outage_keeps_the_token(self):
        browser, _ = self.login()
        value = stored_tokens(USER_A)
        mock("outage", {"enabled": True})
        # two hours, not "never fetched": older than a day is refused while Scoutnet is down
        set_user_attribute(kc_user(USER_A), "scoutnet_last_fetch", str(int((time.time() - 2 * 3600) * 1000)))
        self.assertEqual(self.relogin(browser)[0], "callback")
        self.assertEqual(stored_tokens(USER_A), value)


class Rotation(TokenTest):
    """Restarts Keycloak; the default key is back afterwards."""

    def tearDown(self):
        restart_keycloak()

    def test_rotating_the_key(self):
        browser, tokens = self.login()
        [old] = stored_tokens(USER_A)

        restart_keycloak(E2E_TOKEN_KEY=NEW_KEY, E2E_TOKEN_KEY_PREVIOUS=OLD_KEY)
        make_fetch_due()
        before = fetches()
        status, body = browser.refresh(tokens)
        self.assertEqual(status, 200, body)
        self.assertEqual(fetches(), before + 1, "the token of the previous key still works")
        [new] = stored_tokens(USER_A)
        self.assertNotEqual(kid(new), kid(old), "and is now encrypted with the new key")

        restart_keycloak(E2E_TOKEN_KEY=NEW_KEY)
        self.assert_silent_login_fetches(browser)


class ShortKey(unittest.TestCase):
    """Restarts Keycloak with a key that is too short; the default key is back afterwards."""

    def tearDown(self):
        restart_keycloak()

    def test_keycloak_does_not_start(self):
        with self.assertRaises(AssertionError):
            restart_keycloak(E2E_TOKEN_KEY="too-short")
        self.assertIn("SCOUTID_TOKEN_KEY is set but shorter than 32 characters", keycloak_logs())


class WithoutKey(TokenTest):
    """Restarts Keycloak without SCOUTID_TOKEN_KEY; the default key is back afterwards."""

    def tearDown(self):
        restart_keycloak()

    def test_password_login_works_but_no_token_is_stored_or_used(self):
        browser, tokens = self.login()
        value = stored_tokens(USER_A)
        all_tokens = "SELECT count(*) FROM credential WHERE type = 'scoutnet-token'"
        count = sql(all_tokens)

        restart_keycloak(E2E_TOKEN_KEY="")
        other, _ = self.login(D)
        self.assertEqual(stored_tokens(USER_D), [])
        self.assertEqual(sql(all_tokens), count, "no token row was written")
        self.assert_no_key_behaviour(browser, tokens)
        self.assertEqual(stored_tokens(USER_A), value, "kept for when the key is back")

        set_stored_token(USER_A, mock("issued-tokens")[0])   # clear text is not used either
        kind, page = self.relogin(browser)
        self.assertEqual((kind, page.id), ("page", "login.ftl"))

        kind, params = browser.submit(page, {"username": A[1], "password": A[3], "rememberMe": "on"})
        self.assertEqual(kind, "callback", getattr(params, "id", params))
        self.assertIn("SCOUTID_TOKEN_KEY is not set", keycloak_logs())
