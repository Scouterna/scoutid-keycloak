"""Area: the stored Scoutnet token is encrypted in the database (provider README, "Stored Scoutnet tokens").

The tests read and write the `credential` table with psql. KeyChanges restarts Keycloak with other keys.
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


class TokenStorage(TokenTest):
    def test_stored_tokens_are_encrypted_and_bound_to_their_user(self):
        """Whoever reads the database or an export gets no Scoutnet token, and a stored value only works for the
        user it was stored for. A clear text value of an earlier release is encrypted when used."""
        browser, _ = self.login()
        other, tokens = self.login(D)
        self.assert_silent_login_fetches(browser)
        issued = mock("issued-tokens")
        self.assertEqual(len(issued), 2, "one per login")
        [value] = stored_tokens(USER_A)

        dump = docker("exec", container("postgres"), "pg_dump", "-U", "keycloak", "keycloak")
        keycloak = container("keycloak")
        # a second Keycloak process beside the server, so it needs another management port
        docker("exec", "-e", "KC_HTTP_MANAGEMENT_PORT=19000", keycloak, "/opt/keycloak/bin/kc.sh", "export", "--optimized",
               "--realm", "scoutid", "--users", "same_file", "--dir", "/tmp/e2e-export")
        export = docker("exec", keycloak, "sh", "-c", "cat /tmp/e2e-export/*.json && rm -r /tmp/e2e-export")
        for what, text in (("database dump", dump), ("export", export)):
            self.assertIn(value, text, f"the {what} holds the stored value")
            self.assertEqual([i for i, token in enumerate(issued) if token in text], [], f"tokens in the {what}")

        set_stored_token(USER_D, value)
        self.assert_no_key_behaviour(other, tokens, USER_D)
        self.assertEqual(stored_tokens(USER_D), [value], "not deleted: it may be a key that is missing")

        clear = issued[0]   # A's, as an earlier release stored it
        set_stored_token(USER_A, clear)
        self.assert_silent_login_fetches(browser)
        [value] = stored_tokens(USER_A)
        kid(value)
        self.assertNotIn(clear, value)

    def test_only_scoutnets_own_revocation_deletes_the_token(self):
        """A proxy's refusal or an outage must not cost the member their remember-me; a revocation in Scoutnet does."""
        browser, tokens = self.login()
        value = stored_tokens(USER_A)
        # Refused without Scoutnet's error body, as by a proxy or a wrong SCOUTNET_BASE_URL: the key may be fine.
        for status in (401, 403, 404):
            with self.subTest(status=status):
                mock("outage", {"enabled": True, "status": status})
                make_fetch_due()
                self.assertEqual(browser.refresh(tokens)[0], 400)
                kind, page = self.relogin(browser)
                self.assertEqual((kind, page.id), ("page", "login.ftl"))
                self.assertEqual(stored_tokens(USER_A), value)

        mock("outage", {"enabled": False})
        browser, tokens = self.login()
        value = stored_tokens(USER_A)
        mock("outage", {"enabled": True})
        # two hours, not "never fetched": older than a day is refused while Scoutnet is down
        set_user_attribute(kc_user(USER_A), "scoutnet_last_fetch", str(int((time.time() - 2 * 3600) * 1000)))
        self.assertEqual(self.relogin(browser)[0], "callback")
        self.assertEqual(stored_tokens(USER_A), value)

        mock("outage", {"enabled": False})
        browser, tokens = self.login()
        mock("revoke-tokens/forelder-a")
        make_fetch_due()
        self.assertEqual(browser.refresh(tokens)[0], 400)
        self.assertEqual(stored_tokens(USER_A), [])


class KeyChanges(TokenTest):
    """Restarts Keycloak. The tests run in the order of their names, and the default keys are back afterwards."""

    def setUp(self):
        pass   # each test resets the world itself, once Keycloak is up with the keys it starts from

    @classmethod
    def tearDownClass(cls):
        restart_keycloak()

    def test_1_without_a_token_key_or_with_a_short_one(self):
        """Without SCOUTID_TOKEN_KEY members can log in but nothing is stored or used; a short key stops the start."""
        reset_world(USER_A, USER_D)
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
        self.assertIn("SCOUTID_TOKEN_KEY", keycloak_logs())

        with self.assertRaises(AssertionError):
            restart_keycloak(E2E_TOKEN_KEY="too-short")
        self.assertIn("SCOUTID_TOKEN_KEY", keycloak_logs())

    def test_2_rotating_the_token_key(self):
        """The key is rotated without anyone having to log in again."""
        restart_keycloak()
        reset_world(USER_A, USER_D)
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
