"""SAML services use the same ScoutID login as OIDC ones: IsPassive counts as prompt=none, ForceAuthn as
prompt=login and a Subject NameID as login_hint."""
import base64, html, re, time, unittest, urllib.parse, uuid, zlib
import xml.etree.ElementTree as ET

from .lib import A, KC, REDIRECT_BASE, Browser, reset_world
from .test_multi_account import B, SERVICE, account, end_sessions, live_sessions, log_in, member_no, password

SAML = "e2e-saml-client"
ACS = f"{REDIRECT_BASE}saml"
ENDPOINT = f"{KC}/realms/scoutid/protocol/saml"
PROTOCOL, ASSERTION = "urn:oasis:names:tc:SAML:2.0:protocol", "urn:oasis:names:tc:SAML:2.0:assertion"


def username(who):
    return f"{who[1]}@scoutnet"


def authn_request(passive=False, force=False, hint=None):
    """An unsigned AuthnRequest, as the test client may send it."""
    subject = f"<saml:Subject><saml:NameID>{hint}</saml:NameID></saml:Subject>" if hint else ""
    return (f'<samlp:AuthnRequest xmlns:samlp="{PROTOCOL}" xmlns:saml="{ASSERTION}" ID="_{uuid.uuid4().hex}" Version="2.0" '
            f'IssueInstant="{time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}" AssertionConsumerServiceURL="{ACS}" '
            f'IsPassive="{str(passive).lower()}" ForceAuthn="{str(force).lower()}">'
            f"<saml:Issuer>{SAML}</saml:Issuer>{subject}</samlp:AuthnRequest>").encode()


def answer(kind, page):
    """('saml', (status codes, NameID)) for a response to the service, else ('page', Page)."""
    found = kind == "page" and re.search(r'name="SAMLResponse"\s+value="([^"]+)"', page.body, re.I)
    if not found:
        return kind, page
    root = ET.fromstring(base64.b64decode(html.unescape(found[1])))
    codes = [c.get("Value").rsplit(":", 1)[1] for c in root.iter(f"{{{PROTOCOL}}}StatusCode")]
    name = root.find(f".//{{{ASSERTION}}}NameID")
    return "saml", (codes, None if name is None else name.text)


def saml(browser, binding="redirect", **request):
    """The browser arrives from the service with an AuthnRequest."""
    xml = authn_request(**request)
    if binding == "post":
        return answer(*browser.follow(ENDPOINT, data={"SAMLRequest": base64.b64encode(xml).decode()}))
    deflate = zlib.compressobj(wbits=-15)
    encoded = base64.b64encode(deflate.compress(xml) + deflate.flush()).decode()
    return answer(*browser.follow(ENDPOINT + "?" + urllib.parse.urlencode({"SAMLRequest": encoded})))


def choose(browser, page, who):
    return answer(*browser.submit(page, {"selectedAccount": account(page, who)["key"]}))


class Saml(unittest.TestCase):
    def setUp(self):
        reset_world(username(A), username(B))

    def assert_logged_in(self, result, who):
        kind, value = result
        self.assertEqual((kind, getattr(value, "id", value)), ("saml", (["Success"], username(who))))

    def assert_page(self, result, page_id):
        kind, page = result
        self.assertEqual((kind, getattr(page, "id", page)), ("page", page_id))
        return page

    def assert_no_passive(self, browser, **request):
        for binding in ("redirect", "post"):
            kind, value = saml(browser, binding, passive=True, **request)
            self.assertEqual((kind, getattr(value, "id", value)), ("saml", (["Responder", "NoPassive"], None)), binding)

    def signed_in(self, who=A):
        """A browser where `who` has used the SAML service once (so consent is given)."""
        b = Browser(SERVICE)
        log_in(b, who, SERVICE)
        kind, page = saml(b)
        self.assert_logged_in(choose(b, page, who), who)
        return b

    def test_interactive_login_shows_the_chooser_and_passive_login_is_silent(self):
        b = self.signed_in()
        for binding in ("redirect", "post"):
            self.assert_page(saml(b, binding), "account-chooser.ftl")
            self.assert_logged_in(saml(b, binding, passive=True), A)
            self.assert_logged_in(saml(b, binding, passive=True, hint=A[1]), A)

    def test_passive_login_without_a_usable_account_fails_without_a_page(self):
        self.assert_no_passive(Browser(SERVICE))
        b = self.signed_in()
        end_sessions(A)
        self.assert_no_passive(b)

    def test_passive_login_uses_only_the_account_of_the_service(self):
        b = Browser(SERVICE)
        log_in(b, A, SERVICE)
        log_in(b, B, SERVICE)
        self.assert_no_passive(b)   # two accounts, and the SAML service has used neither
        _, page = saml(b)
        self.assert_logged_in(choose(b, page, B), B)
        self.assert_logged_in(saml(b, passive=True), B)
        self.assert_no_passive(b, hint=A[1])

        # a Subject NameID naming another account: the chooser, with that account first
        page = self.assert_page(saml(b, hint=A[1]), "account-chooser.ftl")
        self.assertEqual(member_no(page.kc["accounts"][0]), A[1])
        self.assert_logged_in(choose(b, page, A), A)
        self.assert_logged_in(saml(b, hint=A[1]), A)   # now the service's account: no chooser

    def test_force_authn_asks_for_the_password(self):
        b = self.signed_in()
        self.assert_no_passive(b, force=True)
        for binding in ("redirect", "post"):
            page = self.assert_page(saml(b, binding, force=True), "login.ftl")
        self.assert_logged_in(answer(*password(b, page, A)), A)

    def test_restarting_a_saml_login_keeps_the_other_accounts(self):
        """The login must not take over the id of another account's session (ScoutidCookieProvider)."""
        b = Browser(SERVICE)
        log_in(b, A, SERVICE)
        _, page = saml(b)
        page = self.assert_page(answer(*b.submit(page, {"action": "add"})), "login.ftl")
        restart = urllib.parse.urljoin(KC, page.kc["url"]["loginRestartFlowUrl"].replace("&amp;", "&"))
        b.follow(restart)
        self.assertEqual(live_sessions(A), 1)
