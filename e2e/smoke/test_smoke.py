"""Browser smoke test: the real login page in a real browser. Runs in the Playwright container
(see run.sh smoke) against the stack's Keycloak, reached on the host network."""
import os, sys, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

# The suite's helpers (stdlib only); run.sh mounts all of e2e/.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from tests.lib import A, REDIRECT, REDIRECT_BASE, REDIRECT_PORT, reset_world

KC = f"http://localhost:{os.environ.get('KEYCLOAK_PORT', '8280')}/realms/scoutid/protocol/openid-connect"
CALLBACK = REDIRECT
AFTER_LOGOUT = REDIRECT_BASE
LOGIN_URL = f"{KC}/auth?" + urlencode(dict(
    client_id="e2e-client", redirect_uri=CALLBACK, response_type="code", scope="openid",
    code_challenge="a" * 43, code_challenge_method="S256"))


class TestClient(BaseHTTPRequestHandler):
    """Answers the test client's redirect targets (the login page redirects there)."""
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"test client")

    log_message = lambda *args: None


class LoginInABrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The user may have a stored consent (or a session) from earlier tests: start clean.
        reset_world(f"{A[1]}@scoutnet")
        cls.client = HTTPServer(("127.0.0.1", int(REDIRECT_PORT)), TestClient)
        threading.Thread(target=cls.client.serve_forever, daemon=True).start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.client.shutdown()
        cls.client.server_close()
        cls.playwright.stop()

    def test_login_page_uses_the_scoutid_theme(self):
        page = self.browser.new_page()
        page.goto(LOGIN_URL)
        page.get_by_label("Användarnamn").wait_for()
        assets = page.eval_on_selector_all("link[rel=stylesheet], script[src]", "e => e.map(x => x.href || x.src)")
        self.assertTrue(any("/login/scoutid/" in a for a in assets), assets)
        self.assertFalse(any("/login/keycloak" in a for a in assets), assets)

    def test_password_login_without_remember_me_and_logout(self):
        page = self.browser.new_page()
        page.set_default_timeout(15000)
        page.goto(LOGIN_URL)
        page.get_by_label("Användarnamn").fill("9100001")
        page.get_by_label("Lösenord").fill("losenA")
        self.assertFalse(page.get_by_label("Kom ihåg mig").is_checked(), "remember me is unchecked")
        page.get_by_role("button", name="Logga in", exact=True).click()
        # Every client asks for consent on the first login (the chart's client policy).
        # By its name, not its label: the label depends on the theme version ("Ja" in Keycloak's page).
        page.locator("[name=accept]").click()
        page.wait_for_url(f"{CALLBACK}?*")
        self.assertIn("code=", page.url)
        self.assertEqual(page.locator("body").inner_text(), "test client")

        # The SSO session ends at logout: the login page is shown again afterwards, or with multi-account
        # the chooser with the account signed out.
        page.goto(f"{KC}/logout?" + urlencode(dict(client_id="e2e-client", post_logout_redirect_uri=AFTER_LOGOUT)))
        page.locator("form button[type=submit]").first.click()  # Keycloak's own, above "all accounts"
        page.wait_for_url(AFTER_LOGOUT)

        # The account stays in the chooser, signed out; remove mode and back; it logs in again with the number filled in.
        page.goto(LOGIN_URL)
        page.get_by_text("Utloggad").wait_for()
        page.get_by_role("button", name="Ta bort ett konto").click()
        page.get_by_role("button", name="Ta bort från den här enheten").wait_for()
        page.get_by_role("button", name="Klar").click()
        card = page.get_by_role("button", name="Förälder A")
        self.assertNotIn("9100001", card.inner_text(), "a signed out card shows the name only")
        card.click()
        self.assertEqual(page.get_by_label("Användarnamn").input_value(), "9100001")

        # Log out all accounts, from the logout page: the device forgets them.
        page.get_by_label("Lösenord").fill("losenA")
        page.get_by_role("button", name="Logga in", exact=True).click()
        page.wait_for_url(f"{CALLBACK}?*")
        page.goto(f"{KC}/logout?client_id=e2e-client")
        page.get_by_role("button", name="Logga ut från alla konton").click()
        page.get_by_text("Du är utloggad från alla konton").wait_for()
        page.goto(LOGIN_URL)
        page.get_by_label("Användarnamn").wait_for()


if __name__ == "__main__":
    unittest.main()
