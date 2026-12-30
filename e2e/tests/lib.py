"""Helpers for the ScoutID e2e suite. Stdlib only.

A `Browser` is one cookie jar following the OIDC authorization code flow (PKCE) against
the real login pages. The ScoutID theme renders pages with JavaScript, so a page is read
from the `kcContext` that Keycloak's FreeMarker template embeds in the HTML.
"""
import base64, copy, hashlib, http.cookiejar, json, os, re, secrets, subprocess, time
import urllib.error, urllib.parse, urllib.request

KC = f"http://localhost:{os.environ.get('KEYCLOAK_PORT', '8280')}"
SCOUTNET = f"http://localhost:{os.environ.get('SCOUTNET_PORT', '8291')}"
REALM = "scoutid"
CLIENT = "e2e-client"
# The relying party's redirect target; nothing listens there except the browser smoke test.
# Change the port (and the overlay follows) if 8299 is taken on this machine.
REDIRECT_PORT = os.environ.get("E2E_REDIRECT_PORT", "8299")
REDIRECT_BASE = f"http://localhost:{REDIRECT_PORT}/"
REDIRECT = f"{REDIRECT_BASE}callback"
OIDC = f"{KC}/realms/{REALM}/protocol/openid-connect"

CONSENT_PAGE = "login-oauth-grant.ftl"
# The compose project of the stack under test (run.sh leaves the name in compose.yaml unless overridden).
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME") or "scoutid-e2e"

# Fixture people, see mock-scoutnet/fixtures.js. key -> (member number, personnummer, password)
A = ("forelder-a", "9100001", "190001010001", "losenA")
B = ("forelder-b", "9100002", "190001020002", "losenB")
D = ("ledare-d", "9100004", "190001040004", "losenD")

# Test clients of the overlay.
SERVICE, OTHER, CONSENT = "e2e-client", "e2e-other-client", "e2e-consent-client"
BARE = "e2e-profile-email-client"  # only the profile and email scopes, so it may ask for no others
BARE_SCOPE = {"scope": "openid profile email"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Page:
    """An HTML page from Keycloak, with the embedded kcContext parsed."""

    def __init__(self, status, body):
        self.status, self.body = status, body
        self.kc = {}
        m = re.search(r"const kcContext = (.*?);\nkcContext\.keycloakifyVersion", body, re.S)
        if m:
            js = re.sub(r"^\s*/\*.*\*/\s*$", "", m.group(1), flags=re.M)  # comment lines
            js = re.sub(r'^\s*"\w+": function .*$', "", js, flags=re.M)  # one-line functions
            self.kc = json.loads(re.sub(r",(\s*[}\]])", r"\1", js), strict=False)  # trailing commas
        self.id = (re.search(r'kcContext\.pageId = "([^"]+)"', body) or [None, None])[1]
        url = self.kc.get("url", {})
        self.action = url.get("oauthAction") if self.id == CONSENT_PAGE else url.get("loginAction")

    @property
    def error(self):
        """The message shown on the form, if any."""
        return (self.kc.get("message") or {}).get("summary") if (self.kc.get("message") or {}).get("type") == "error" else None


class LocalhostPolicy(http.cookiejar.DefaultCookiePolicy):
    """Keycloak sets Secure cookies (SameSite=None). Real browsers treat http://localhost as a
    secure context and accept and send them; urllib does not, so say so."""
    def return_ok_secure(self, cookie, request):
        return True

    def set_ok_secure(self, cookie, request):
        return True


class Browser:
    def __init__(self, client=CLIENT):
        self.client = client
        self.secret = {}   # {"client_secret": ...} for a confidential client
        self.jar = http.cookiejar.CookieJar(policy=LocalhostPolicy())
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)
        self.verifier = None
        self.scope = "openid profile email phone scoutnet-memberships"
        # Every relying party asks for consent on the first login. By default the browser answers
        # "accept" like a user would, so a test about something else is not about consent; set to
        # "cancel" to decline, or None to be handed the consent page.
        self.consent = "accept"
        # The Set-Cookie headers of every response so far, one list per response (a dict of headers keeps only one).
        self.set_cookies = []

    def cookie_names(self):
        return {c.name for c in self.jar}

    def request(self, url, data=None, headers=None):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        try:
            r = self.op.open(urllib.request.Request(url, data=body, headers=headers or {}))
            self.set_cookies.append(r.headers.get_all("Set-Cookie") or [])
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            self.set_cookies.append(e.headers.get_all("Set-Cookie") or [])
            return e.code, dict(e.headers), e.read().decode("utf-8", "replace")

    def follow(self, url, data=None, stop=REDIRECT):
        """Follow redirects until `stop` -> ('callback', params), or an HTML page -> ('page', Page)."""
        for _ in range(20):
            if url.startswith(stop):
                u = urllib.parse.urlparse(url)
                return "callback", {k: v[0] for k, v in urllib.parse.parse_qs(u.query or u.fragment).items()}
            status, headers, body = self.request(url, data)
            data = None
            if status in (301, 302, 303, 307):
                url = urllib.parse.urljoin(url, headers["Location"])
                continue
            page = Page(status, body)
            if page.id == CONSENT_PAGE and self.consent:
                url, data = self.action_url(page), {"code": page.kc["oauth"]["code"], self.consent: "x"}
                continue
            return "page", page
        raise RuntimeError("too many redirects")

    def authorize(self, scope=None, **extra):
        """Start an authorization code flow with PKCE. Returns what the browser would see."""
        self.verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        q = dict(client_id=self.client, redirect_uri=REDIRECT, response_type="code", scope=scope or self.scope,
                 state=secrets.token_hex(4), nonce=secrets.token_hex(4),
                 code_challenge=challenge, code_challenge_method="S256", **extra)
        return self.follow(f"{OIDC}/auth?" + urllib.parse.urlencode(q))

    def action_url(self, page):
        return urllib.parse.urljoin(KC, page.action.replace("&amp;", "&"))

    def submit(self, page, form):
        return self.follow(self.action_url(page), data=form)

    def login(self, who, username=None, password=None, remember=False, **authorize_args):
        """Full password login. Returns ('callback', params) on success, else ('page', Page)."""
        kind, page = self.authorize(**authorize_args)
        assert kind == "page" and page.id == "login.ftl", (kind, getattr(page, "id", page))
        form = {"username": username or who[1], "password": password or who[3]}
        if remember:
            form["rememberMe"] = "on"
        return self.submit(page, form)

    def tokens(self, params):
        """Exchange the code from the callback. Returns the token response plus decoded id/access tokens."""
        status, _, body = self.request(f"{OIDC}/token", data=dict(
            grant_type="authorization_code", code=params["code"], client_id=self.client,
            redirect_uri=REDIRECT, code_verifier=self.verifier, **self.secret))
        assert status == 200, (status, body)
        t = json.loads(body)
        t["id"], t["at"] = decode_jwt(t["id_token"]), decode_jwt(t["access_token"])
        return t

    def login_tokens(self, who, **kw):
        kind, res = self.login(who, **kw)
        assert kind == "callback", f"login failed: {getattr(res, 'id', res)} {getattr(res, 'error', '')}"
        return self.tokens(res)

    def refresh(self, tokens):
        """Refresh-token grant. Returns (status, response), with the tokens decoded on success."""
        status, _, body = self.request(f"{OIDC}/token", data=dict(
            grant_type="refresh_token", refresh_token=tokens["refresh_token"], client_id=self.client, **self.secret))
        t = json.loads(body)
        if status == 200:
            t["id"], t["at"] = decode_jwt(t["id_token"]), decode_jwt(t["access_token"])
        return status, t

    def userinfo(self, access_token):
        status, _, body = self.request(f"{OIDC}/userinfo", headers={"Authorization": f"Bearer {access_token}"})
        return status, (json.loads(body) if status == 200 else body)

    def logout(self, id_token):
        q = urllib.parse.urlencode(dict(id_token_hint=id_token, post_logout_redirect_uri=REDIRECT_BASE,
                                        client_id=self.client))
        return self.follow(f"{OIDC}/logout?{q}", stop=REDIRECT_BASE)


def decode_jwt(tok):
    p = tok.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))


def mock(path, body=None):
    """Call the mock Scoutnet's admin endpoint: `state` is a GET, everything else a POST with a JSON body."""
    get = path == "state"
    req = urllib.request.Request(f"{SCOUTNET}/admin/{path}", method="GET" if get else "POST",
                                 data=None if get else json.dumps(body or {}).encode(),
                                 headers={} if get else {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))


_admin_token = {"value": None, "expires": 0.0}


def admin_token():
    """The bootstrap admin's token, reused until shortly before it expires."""
    if time.time() >= _admin_token["expires"]:
        data = urllib.parse.urlencode(dict(grant_type="password", client_id="admin-cli", username="admin", password="admin")).encode()
        t = json.load(urllib.request.urlopen(urllib.request.Request(
            f"{KC}/realms/master/protocol/openid-connect/token", data=data)))
        _admin_token.update(value=t["access_token"], expires=time.time() + t["expires_in"] - 10)
    return _admin_token["value"]


def kc_admin(path, method="GET", body=None, realm=REALM):
    """Call Keycloak's admin REST API of a realm (scoutid) as the bootstrap admin."""
    req = urllib.request.Request(f"{KC}/admin/realms/{realm}/{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {admin_token()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        raw = r.read()
    return json.loads(raw) if raw else None


def kc_user(username):
    users = kc_admin(f"users?exact=true&username={urllib.parse.quote(username)}")
    return users[0] if users else None


def set_user_attribute(user, name, value):
    user = kc_admin(f"users/{user['id']}")
    user.setdefault("attributes", {})[name] = [value]
    kc_admin(f"users/{user['id']}", "PUT", user)


def reset_world(*usernames):
    """Clean slate, so tests do not depend on a fresh start: mock Scoutnet fixtures reset, all sessions ended,
    and the given Keycloak users deleted (with their stored tokens; the provider recreates them at login)."""
    mock("reset")
    kc_admin("logout-all", "POST")
    for name in usernames:
        user = kc_user(name)
        if user:
            kc_admin(f"users/{user['id']}", "DELETE")


def docker(*args, **kw):
    """Run a docker command and return its output; the output is in the error if it fails."""
    r = subprocess.run(["docker", *args], text=True, **{"stdout": subprocess.PIPE, "stderr": subprocess.PIPE} | kw)
    assert r.returncode == 0, f"docker {' '.join(args[:3])} ...: {(r.stdout + (r.stderr or ""))[-3000:]}"
    return r.stdout


def container(service, running=True):
    cid = docker("ps", "-q" if running else "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}",
                 "--filter", f"label=com.docker.compose.service={service}").strip()
    assert cid, f"no {service} container in compose project {PROJECT}"
    return cid


def keycloak_logs():
    """Both streams: Keycloak writes a failed start to stderr."""
    return docker("logs", container("keycloak", running=False), stderr=subprocess.STDOUT)


def sql(query):
    """Run SQL in Keycloak's database; returns the output lines, columns separated by |."""
    return docker("exec", container("postgres"), "psql", "-U", "keycloak", "-d", "keycloak",
                  "-v", "ON_ERROR_STOP=1", "-tAc", query).splitlines()


def stored_tokens(username):
    """The secret values of the user's stored Scoutnet token credentials, as they are in the database."""
    return sql("SELECT c.secret_data FROM credential c JOIN user_entity u ON u.id = c.user_id "
               f"WHERE u.username = '{username}' AND c.type = 'scoutnet-token'")


def set_stored_token(username, value):
    """Overwrite the user's stored token in the database, as somebody with write access to it could."""
    sql(f"UPDATE credential SET secret_data = '{value}' WHERE type = 'scoutnet-token' "
        f"AND user_id IN (SELECT id FROM user_entity WHERE username = '{username}')")
    kc_admin("clear-user-cache", "POST")


def restart_keycloak(**env):
    """Recreate the Keycloak container, on the same database, with compose variables from `env`
    (E2E_TOKEN_KEY, E2E_TOKEN_KEY_PREVIOUS); those not given get their defaults from compose.yaml."""
    info = json.loads(docker("inspect", container("keycloak", running=False)))[0]   # it may not have started
    files = info["Config"]["Labels"]["com.docker.compose.project.config_files"].split(",")
    env = dict(os.environ, SCOUTID_IMAGE=info["Config"]["Image"], SCOUTID_HELM_DIR=".", **env)
    dev_jars = {"/opt/scoutid-dev/provider.jar": "DEV_PROVIDER_JAR", "/opt/scoutid-dev/theme.jar": "DEV_THEME_JAR"}
    env.update({dev_jars[m["Destination"]]: m["Source"] for m in info["Mounts"] if m["Destination"] in dev_jars})
    docker("compose", "-p", PROJECT, *[a for f in files for a in ("-f", f)],
           "up", "-d", "--wait", "--no-deps", "keycloak", env=env)


# Several accounts in one browser.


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
