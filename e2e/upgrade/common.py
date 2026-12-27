"""Shared by the upgrade test steps. State created before the upgrade is kept in the file named by
UPGRADE_STATE (set by run.sh upgrade) as JSON."""
import html, json, os, pickle, base64, re, urllib.parse

from tests.lib import KC, Browser, kc_admin, kc_user

BANKID_USER = "forelder-a"   # in the fake BankID realm; the password is the username


def load():
    with open(os.environ["UPGRADE_STATE"]) as f:
        return json.loads(f.read() or "{}")


def save(**items):
    state = load() | items
    with open(os.environ["UPGRADE_STATE"], "w") as f:
        json.dump(state, f)


def snapshot(username):
    """Everything about a user that has to survive an upgrade. Credential ids are stable, so a
    re-created credential would show up as a difference."""
    user = kc_user(username)
    assert user, f"user {username} does not exist"
    credentials = kc_admin(f"users/{user['id']}/credentials")
    return dict(
        id=user["id"], email=user.get("email"), attributes=user.get("attributes"),
        credentials=sorted([c["id"], c["type"], c.get("credentialData")] for c in credentials),
        federated=sorted(i["identityProvider"] for i in kc_admin(f"users/{user['id']}/federated-identity")))


def login_with_bankid(browser):
    """First broker login through the fake BankID realm (a plain Keycloak login form)."""
    kind, page = browser.authorize()
    kind, form = browser.follow(urllib.parse.urljoin(KC, page.kc["social"]["providers"][0]["loginUrl"]))
    action = html.unescape(re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', form.body).group(1))
    kind, params = browser.follow(action, data=dict(username=BANKID_USER, password=BANKID_USER))
    assert kind == "callback", f"BankID login failed: {getattr(params, 'id', params)}"
    return browser.tokens(params)


def realm_export():
    return kc_admin("partial-export?exportClients=true&exportGroupsAndRoles=true", "POST")


def dump_cookies(browser):
    return base64.b64encode(pickle.dumps(list(browser.jar))).decode()


def browser_with(cookies):
    b = Browser()
    for c in pickle.loads(base64.b64decode(cookies)):
        b.jar.set_cookie(c)
    return b
