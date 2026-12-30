"""Demo service for trying ScoutID by hand. Demo only: never point it at a real deployment.

An OpenID Connect relying party for the e2e stack (demo/run.sh starts both). It uses the e2e test
clients (public, PKCE), shows who is logged in and the token claims, and offers login variants and
logout. At startup it exempts one client from consent through the admin API, the way an admin
exempts a first-party service, and switches off the e2e suite's fake e-ID provider. "Nollställ demon" wipes
all users, sessions and the mock Scoutnet's changes. Standard library only.
"""
import base64
import hashlib
import html
import http.server
import json
import os
import secrets
import sys
import time
import urllib.parse
import urllib.request

KC = os.environ.get("KC_URL", "http://localhost:8380")
SCOUTNET = os.environ.get("SCOUTNET_URL", "http://localhost:8391")  # the mock Scoutnet
REALM = os.environ.get("REALM", "scoutid")
PORT = int(os.environ.get("PORT", "8399"))
BASE = f"http://localhost:{PORT}"
ISSUER = f"{KC}/realms/{REALM}/protocol/openid-connect"
CLIENTS = {
    "e2e-client": "Undantagen från samtycke (förstapartstjänst, standard 60 min)",
    "e2e-consent-client": "Ny tjänst, frågar om samtycke (standard 60 min)",
    "e2e-high-client": "Tjänst med hög säkerhetsnivå, frågar om samtycke (färsk data 15 min)",
    "e2e-low-client": "Tjänst med låg säkerhetsnivå, frågar om samtycke (24 h)",
}
# The accounts of the mock Scoutnet (e2e/mock-scoutnet/fixtures.js). All of them are fake.
SCOUTNET_USERS = [
    ("9100001", "losenA", "Förälder A", "medlem, roller i kår och avdelning"),
    ("9100002", "losenB", "Förälder B", "medlem, inga roller"),
    ("9100003", "losenC", "Förälder C", "inte aktiv medlem"),
    ("9100004", "losenD", "Ledare D", "medlem, ledarroller, kår-e-post"),
    ("9100005", "losenA", "Barn 1", "medlem, barn (ingen e-post)"),
]
EXEMPT = "e2e-client"  # exempted from consent at startup, like a first-party service
pending = {}   # state -> (client, verifier)
sessions = {}  # sid -> {client: token response}


def b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def claims(jwt):
    part = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def page(body):
    return f"""<!doctype html><meta charset=utf-8><title>ScoutID demo</title>
<style>body{{font-family:system-ui;max-width:900px;margin:2em auto;padding:0 1em}}
table{{border-collapse:collapse}} td,th{{text-align:left;padding:.2em .8em .2em 0}}
.card{{border:1px solid #ccc;border-radius:8px;padding:1em;margin:1em 0}}
a.b{{display:inline-block;margin:.2em;padding:.4em .8em;border-radius:6px;background:#003660;color:#fff;text-decoration:none}}
a.s{{background:#666}} pre{{background:#f4f4f4;padding:.6em;overflow:auto;font-size:12px}}</style>
<h1>ScoutID demo</h1><p><a class=b href="{KC}/realms/{REALM}/account/applications">Mitt konto: appar och åtkomst</a> <a class="b s" href="{KC}/realms/{REALM}/account/account-security/device-activity">Inloggade enheter</a></p>{body}"""


def local_only():
    # The demo changes realms, identity providers and users: never anything but a local demo.
    for url in (KC, SCOUTNET):
        if urllib.parse.urlparse(url).hostname not in ("localhost", "127.0.0.1"):
            sys.exit(f"refusing to use {url}: the demo only runs against a Keycloak and mock Scoutnet on localhost")


def admin_api(tries=60):
    """A function calling the Keycloak admin API (call(method, path, body, realm)), or None if unreachable."""
    admin = os.environ.get("KC_ADMIN", "admin")
    password = os.environ.get("KC_ADMIN_PASSWORD", "admin")
    for _ in range(tries):
        try:
            form = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli",
                                           "username": admin, "password": password}).encode()
            with urllib.request.urlopen(f"{KC}/realms/master/protocol/openid-connect/token", form) as r:
                token = json.load(r)["access_token"]
            break
        except OSError:
            time.sleep(2)
    else:
        return None

    def call(method, path, body=None, realm=REALM):
        req = urllib.request.Request(f"{KC}/admin/realms/{realm}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.load(r) if r.length else None
    return call


def configure():
    """Exempt EXEMPT from consent, set the services' address and switch off identity providers. Every new client
    asks for consent (the chart's client policy), and an admin switches it off for first-party services."""
    local_only()
    call = admin_api()
    if not call:
        print("could not reach the Keycloak admin API; the demo is not configured", flush=True)
        return

    # The e2e suite's fake e-ID provider is not part of the demo: BankID login comes in a later phase.
    for idp in call("GET", "/identity-provider/instances") or []:
        if idp["enabled"]:
            idp["enabled"] = False
            call("PUT", f"/identity-provider/instances/{idp['alias']}", idp)
            print(f"identity provider {idp['alias']}: switched off", flush=True)

    for client_id in CLIENTS:
        client = call("GET", f"/clients?clientId={client_id}")[0]
        # The service's address, as every real service should have it: the error page offers the way back to it.
        client["baseUrl"] = f"{BASE}/"
        if client_id == EXEMPT:
            client["consentRequired"] = False
        call("PUT", f"/clients/{client['id']}", client)
    print(f"{EXEMPT}: consent switched off; services' address set to {BASE}/", flush=True)


# Keycloak's and ScoutID's browser cookies (all on localhost, so the demo can expire them for the browser).
KC_COOKIES = ["KEYCLOAK_IDENTITY", "KEYCLOAK_IDENTITY_LEGACY", "KEYCLOAK_SESSION", "KEYCLOAK_SESSION_LEGACY",
              "AUTH_SESSION_ID", "AUTH_SESSION_ID_LEGACY", "KC_AUTH_SESSION_HASH", "KC_RESTART",
              "SCOUTID_DEVICE", "SCOUTID_BROWSER"]


def reset():
    """Wipe the demo: every user of the realm (with their sessions, consents and stored tokens) and the mock
    Scoutnet's changes. The realm config stays. Returns a list of what failed."""
    local_only()
    failed = []
    call = admin_api(tries=3)
    if not call:
        return ["Keycloaks admin-API svarar inte"]
    while True:
        users = call("GET", "/users?first=0&max=100&briefRepresentation=true") or []
        if not users:
            break
        for u in users:
            call("DELETE", f"/users/{u['id']}")
    try:
        req = urllib.request.Request(f"{SCOUTNET}/admin/reset", data=b"{}", method="POST",
                                     headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req).close()
    except OSError:
        failed.append("mock-Scoutnet")
    pending.clear()
    sessions.clear()
    print("demo reset" + (f" (failed: {failed})" if failed else ""), flush=True)
    return failed


def users_table():
    rows = "".join(f"<tr><td><code>{u}</code></td><td><code>{p}</code></td><td>{html.escape(n)}</td><td>{html.escape(d)}</td></tr>"
                   for u, p, n, d in SCOUTNET_USERS)
    return (f"<details class=card open><summary><b>Testkonton</b> (alla påhittade)</summary>"
            f"<p>Logga in med medlemsnummer och lösenord (mock-Scoutnet):</p>"
            f"<table><tr><th>Medlemsnummer</th><th>Lösenord</th><th>Namn</th><th></th></tr>{rows}</table>"
            f"</details>")


class H(http.server.BaseHTTPRequestHandler):
    def sid(self):
        for c in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = c.strip().partition("=")
            if k == "demo_sid" and v in sessions:
                return v, None
        v = secrets.token_urlsafe(16)
        sessions[v] = {}
        return v, f"demo_sid={v}; Path=/; HttpOnly; SameSite=Lax"

    def send(self, code, body="", headers=None):
        self.send_response(code)
        for k, v in (headers or {}).items():
            for one in (v if isinstance(v, list) else [v]):
                self.send_header(k, one)
        if body:
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        if body:
            self.wfile.write(body.encode())

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        sid, setc = self.sid()
        hdr = {"Set-Cookie": setc} if setc else {}
        mine = sessions[sid]
        if u.path == "/login":
            client = q.get("client", "e2e-client")
            verifier = secrets.token_urlsafe(48)
            state = secrets.token_urlsafe(16)
            pending[state] = (client, verifier, sid)
            p = {"client_id": client, "response_type": "code", "scope": "openid",
                 "redirect_uri": f"{BASE}/callback", "state": state,
                 "code_challenge": b64url(hashlib.sha256(verifier.encode()).digest()),
                 "code_challenge_method": "S256"}
            for k in ("prompt", "max_age", "login_hint", "kc_idp_hint"):
                if q.get(k):
                    p[k] = q[k]
            hdr["Location"] = f"{ISSUER}/auth?{urllib.parse.urlencode(p)}"
            return self.send(302, headers=hdr)
        if u.path == "/callback":
            st = pending.pop(q.get("state", ""), None)
            if not st:
                return self.send(400, page("<p>Okänt eller använt state.</p><a href=/>Tillbaka</a>"), hdr)
            client, verifier, _ = st
            if "error" in q:
                msg = html.escape(f"{q.get('error')}: {q.get('error_description', '')}")
                return self.send(200, page(f"<div class=card><b>{html.escape(client)}</b> fick fel: {msg}</div><a href=/>Tillbaka</a>"), hdr)
            data = urllib.parse.urlencode({"grant_type": "authorization_code", "code": q["code"],
                                           "redirect_uri": f"{BASE}/callback", "client_id": client,
                                           "code_verifier": verifier}).encode()
            try:
                with urllib.request.urlopen(f"{ISSUER}/token", data) as r:
                    mine[client] = json.load(r)
            except urllib.error.HTTPError as e:
                return self.send(200, page(f"<pre>{html.escape(e.read().decode())}</pre><a href=/>Tillbaka</a>"), hdr)
            hdr["Location"] = "/"
            return self.send(302, headers=hdr)
        if u.path == "/refresh":
            client = q.get("client")
            t = mine.get(client)
            if t:
                data = urllib.parse.urlencode({"grant_type": "refresh_token", "client_id": client,
                                               "refresh_token": t["refresh_token"]}).encode()
                try:
                    with urllib.request.urlopen(f"{ISSUER}/token", data) as r:
                        mine[client] = json.load(r)
                except urllib.error.HTTPError as e:
                    body = html.escape(e.read().decode())
                    mine.pop(client, None)
                    return self.send(200, page(f"<p>Förnyelse nekad ({e.code}), lokal session avslutad:</p><pre>{body}</pre><a href=/>Tillbaka</a>"), hdr)
            hdr["Location"] = "/"
            return self.send(302, headers=hdr)
        if u.path == "/logout":
            client = q.get("client")
            t = mine.pop(client, None)
            if not t:
                hdr["Location"] = "/"
                return self.send(302, headers=hdr)
            p = {"id_token_hint": t["id_token"], "post_logout_redirect_uri": f"{BASE}/", "client_id": client}
            hdr["Location"] = f"{ISSUER}/logout?{urllib.parse.urlencode(p)}"
            return self.send(302, headers=hdr)
        if u.path == "/":
            out = []
            for client, label in CLIENTS.items():
                c = html.escape(client)
                links = "".join(
                    f'<a class="b{s}" href="/login?client={c}{extra}">{t}</a>' for t, extra, s in [
                        ("Logga in", "", ""), ("Välj konto", "&prompt=select_account", ""),
                        ("Tvinga lösenord", "&prompt=login", " s"), ("Tyst (prompt=none)", "&prompt=none", " s")])
                t = mine.get(client)
                if t:
                    cl = claims(t["id_token"])
                    who = html.escape(f"{cl.get('name', '?')} · {cl.get('preferred_username', '?')}")
                    info = (f"<p>Inloggad som <b>{who}</b></p>"
                            f'<a class="b" href="/refresh?client={c}">Förnya token</a>'
                            f'<a class="b s" href="/logout?client={c}">Logga ut</a>'
                            f"<details><summary>ID-token</summary><pre>{html.escape(json.dumps(cl, indent=2, ensure_ascii=False))}</pre></details>"
                            f"<details><summary>Access-token</summary><pre>{html.escape(json.dumps(claims(t['access_token']), indent=2, ensure_ascii=False))}</pre></details>")
                else:
                    info = "<p>Inte inloggad.</p>"
                out.append(f"<div class=card><h3>{html.escape(label)} <small>({c})</small></h3>{links}{info}</div>")
            done = "<p><b>Demon är nollställd.</b></p>" if q.get("nollstalld") else ""
            wipe = ('<form method=post action=/reset style="display:inline" '
                    'onsubmit="return confirm(\'Ta bort alla användare, samtycken och sessioner i demon?\')">'
                    '<button style="margin:.2em;padding:.4em .8em;border:0;border-radius:6px;background:#a33;color:#fff;font:inherit;cursor:pointer">Nollställ demon</button></form>'
                    ' <small>Tar bort alla användare, sessioner och samtycken, och mock-Scoutnets ändringar.</small>')
            return self.send(200, page(done + f"<p>{wipe}</p>" + users_table() + "".join(out)), hdr)
        self.send(404, page("<p>Hittades inte.</p>"), hdr)

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/reset":
            return self.send(404, page("<p>Hittades inte.</p>"))
        # A plain form post from this page only: refuse other sites' forms.
        if self.headers.get("Origin") not in (None, BASE, BASE.replace("localhost", "127.0.0.1")):
            return self.send(403, page("<p>Nekad.</p>"))
        failed = reset()
        expire = [f"{n}=; Max-Age=0; Path={path}" for n in KC_COOKIES for path in (f"/realms/{REALM}/", f"/realms/{REALM}")]
        expire.append("demo_sid=; Max-Age=0; Path=/")
        if failed:
            return self.send(200, page(f"<p>Nollställt, utom: {html.escape(', '.join(failed))}.</p><a href=/>Tillbaka</a>"),
                             {"Set-Cookie": expire})
        return self.send(303, headers={"Set-Cookie": expire, "Location": "/?nollstalld=1"})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    configure()
    print(f"demo on {BASE}, Keycloak {KC}", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
