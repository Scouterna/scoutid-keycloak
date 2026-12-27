"""Browser smoke test: the real login page in a real browser. Runs in the Playwright container
(see run.sh smoke) against the stack's Keycloak, reached on the host network."""
import os, threading, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

KC = f"http://localhost:{os.environ.get('KEYCLOAK_PORT', '8280')}/realms/scoutid/protocol/openid-connect"
CALLBACK = "http://localhost:8299/callback"
AFTER_LOGOUT = "http://localhost:8299/"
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
        cls.client = HTTPServer(("127.0.0.1", 8299), TestClient)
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
        page.wait_for_url(f"{CALLBACK}?*")
        self.assertIn("code=", page.url)
        self.assertEqual(page.locator("body").inner_text(), "test client")

        # The SSO session ends at logout: the login page is shown again afterwards.
        page.goto(f"{KC}/logout?" + urlencode(dict(client_id="e2e-client", post_logout_redirect_uri=AFTER_LOGOUT)))
        page.locator("form button[type=submit]").click()
        page.wait_for_url(AFTER_LOGOUT)
        page.goto(LOGIN_URL)
        page.get_by_label("Användarnamn").wait_for()


if __name__ == "__main__":
    unittest.main()
