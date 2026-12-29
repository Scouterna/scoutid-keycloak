#!/usr/bin/env python3
"""Does Scoutnet still answer as it did when its answers were recorded (mock-scoutnet/responses/)?

Status codes, content types, the keys and types of bodies and tokens, and how tokens behave; never values.
A handful of requests with the test accounts, a few seconds. The accounts come from the environment
(SCOUTNET_TEST_ADULT_USERNAME, SCOUTNET_TEST_MINOR_USERNAME, SCOUTNET_TEST_PASSWORD) or else from the plain
KEY=VALUE file SCOUTNET_TEST_ENV_FILE (default ~/.config/scoutid/scoutnet-test.env).

  scoutnet-check.py [--base URL]   default https://scoutnet.se; the suite also runs it against the mock
  scoutnet-check.py --revocation   by hand: what a token revoked on the member's profile page gets

Stdlib only. Output names keys and types only: the CI log is public and the answers hold personal data.
"""
import argparse, base64, json, os, pathlib, re, sys, urllib.error, urllib.request

RECORDED = pathlib.Path(__file__).resolve().parent / "mock-scoutnet" / "responses"
AGENT = "ScoutID-e2e-check"      # Scoutnet ties a token to the User-Agent that asked for it
APP = {"app_id": "scoutid-e2e-check", "app_name": "ScoutID e2e", "device_name": "scoutnet-check"}
DATES = (r"\d{4}-\d{2}-\d{2}", r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")
OPTIONAL = {"roles"}             # a group membership without a role has no `roles` key
problems = []


def accounts():
    env = dict(os.environ)
    if not env.get("SCOUTNET_TEST_PASSWORD"):
        if env.get("GITHUB_ACTIONS"):
            sys.exit("the environment scoutnet-test lacks the secret SCOUTNET_TEST_PASSWORD (see README.md)")
        path = env.get("SCOUTNET_TEST_ENV_FILE") or "~/.config/scoutid/scoutnet-test.env"
        lines = pathlib.Path(path).expanduser().read_text(encoding="utf-8").split("\n")
        env.update(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    return env


def request(base, path, token=None, body=None, post=False, agent=AGENT):
    """(status, content type, parsed JSON or None)."""
    headers = {"Accept": "application/json", "User-Agent": agent}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = b"" if post else None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(base + path, data, headers), timeout=20) as response:
            status, raw, kind = response.status, response.read(), response.headers.get("Content-Type")
    except urllib.error.HTTPError as e:
        status, raw, kind = e.code, e.read(), e.headers.get("Content-Type")
    try:
        return status, kind, json.loads(raw)
    except ValueError:
        return status, kind, None


def describe(value):
    return {dict: "object", list: "list", str: "string", bool: "boolean", int: "number", float: "number",
            type(None): "null"}[type(value)]


def is_map(value):
    """An object keyed by ids."""
    return isinstance(value, dict) and bool(value) and all(key.isdigit() for key in value)


def compare(want, got, path):
    """Note where `got` differs from the recorded `want` in keys or types."""
    if want is None:                                  # recorded as absent: anything may be there now
        return
    if got is None and isinstance(want, dict):        # troop, patrol
        return
    if (want == [] and isinstance(got, dict)) or (got == [] and isinstance(want, dict)):
        return                                        # PHP writes an empty object as []
    if type(want) is not type(got):
        problems.append(f"{path}: {describe(want)} recorded, now {describe(got)}")
    elif is_map(want):
        sample = next(iter(want.values()))
        for key, value in got.items():
            if not key.isdigit():
                problems.append(f"{path}: a key that is not an id")
            compare(sample, value, f"{path}.<id>")
    elif isinstance(want, dict):
        for key in want.keys() - got.keys() - OPTIONAL:
            problems.append(f"{path}.{key}: missing")
        for key in got.keys() - want.keys() - OPTIONAL:
            problems.append(f"{path}.{key}: new ({describe(got[key])})")
        for key in want.keys() & got.keys():
            compare(want[key], got[key], f"{path}.{key}")
    elif isinstance(want, list):
        for value in got[:len(got) if want else 0]:
            compare(want[0], value, f"{path}[]")
    elif isinstance(want, str) and any(re.fullmatch(f, want) and not re.fullmatch(f, got) for f in DATES):
        problems.append(f"{path}: another date format")


def payload(token):
    """The claims of a JWT, as their types: `app_id` and `exp` say whether it expires."""
    part = token.split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    return {key: describe(value) for key, value in claims.items()}


def expect(name, result):
    """Compare an answer with the recording `name`; returns its body."""
    status, kind, body = result
    recorded = json.loads((RECORDED / f"{name}.json").read_text(encoding="utf-8"))
    before = len(problems)
    if status != recorded["status"]:
        problems.append(f"{name}: status {recorded['status']} recorded, now {status}")
    elif kind.split(";")[0] != recorded["headers"]["content-type"].split(";")[0]:
        problems.append(f"{name}: content type {recorded['headers']['content-type']} recorded, now {kind}")
    elif kind.startswith("application/json"):
        compare(recorded["body"], body, name)
        if status == 200 and "token" in recorded["body"] and isinstance((body or {}).get("token"), str):
            want, got = payload(recorded["body"]["token"]), payload(body["token"])
            if want != got:
                problems.append(f"{name}.token: payload {want} recorded, now {got}")
    print(f"{'ok  ' if len(problems) == before else 'DIFF'} {name} ({status})")
    return body


class Scoutnet:
    def __init__(self, base, env):
        self.base, self.env = base, env

    def __call__(self, path, *args, **kwargs):
        return request(self.base, path, *args, **kwargs)

    def login(self, kind, agent=AGENT, **app):
        """The result of a login that must work: after a refusal nothing else is tried."""
        result = self("/api/authenticate", agent=agent, body={
            "username": self.env[f"SCOUTNET_TEST_{kind}_USERNAME"], "password": self.env["SCOUTNET_TEST_PASSWORD"], **app})
        if result[0] != 200:
            sys.exit(f"login of the {kind.lower()} test account failed: {result[0]} {(result[2] or {}).get('err')}")
        return result


def check(scoutnet):
    expect("authenticate_unknown_user",
           scoutnet("/api/authenticate", body={"username": "9999999", "password": "not-a-password"}))
    # The one value that matters: on this `err` the provider keeps its stored token (something stripped the header).
    no_token = expect("profile_no_token", scoutnet("/api/get/profile"))
    recorded = json.loads((RECORDED / "profile_no_token.json").read_text(encoding="utf-8"))["body"]["err"]
    if (no_token or {}).get("err") != recorded:
        problems.append("profile_no_token.err: another text than recorded")
    expect("profile_unrecognised_token", scoutnet("/api/get/profile", "not-a-scoutnet-token"))
    expect("unknown_url", scoutnet("/api/get/no_such_thing"))

    minor = expect("authenticate_ok_minor", scoutnet.login("MINOR", **APP))["token"]
    expect("profile_ok_minor", scoutnet("/api/get/profile", minor))
    expect("user_roles_ok_minor", scoutnet("/api/get/user_roles", minor))

    token = expect("authenticate_ok", scoutnet.login("ADULT", **APP))["token"]
    expect("profile_ok", scoutnet("/api/get/profile", token))
    expect("user_roles_ok", scoutnet("/api/get/user_roles", token))
    # The provider relies on these. A token is bound to its User-Agent. A login from another one without an app_id,
    # or with another app_id (another deployment), leaves a persistent token alone.
    expect("profile_invalid_token", scoutnet("/api/get/profile", token, agent="another-agent"))
    scoutnet.login("ADULT", agent="ScoutID-e2e-check-login")
    scoutnet.login("ADULT", **{**APP, "app_id": APP["app_id"] + "-other"})
    expect("profile_ok", scoutnet("/api/get/profile", token))
    # A dead token, here replaced: 401 with the error body, for which the provider deletes its stored token.
    scoutnet.login("ADULT", **APP)
    expect("profile_invalid_token", scoutnet("/api/get/profile", token))
    expect("profile_invalid_token", scoutnet("/api/get/user_roles", token))


def revocation(scoutnet):
    token = scoutnet.login("ADULT", **APP)[2]["token"]
    input(f'Revoke "{APP["app_name"]}" (device "{APP["device_name"]}") on the adult test member\'s profile page '
          "in Scoutnet, then press Enter. ")
    status, kind, body = scoutnet("/api/get/profile", token)
    print(f"profile: {status} {kind}, error body: {isinstance((body or {}).get('err'), str)}")
    print("The provider deletes a stored token on a 401 with a JSON error body, unless its err says no token was sent.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default="https://scoutnet.se")
    parser.add_argument("--revocation", action="store_true")
    args = parser.parse_args()
    scoutnet = Scoutnet(args.base, accounts())
    if args.revocation:
        return revocation(scoutnet)
    check(scoutnet)
    if problems:
        sys.exit("\nScoutnet no longer answers as recorded:\n  " + "\n  ".join(problems))


if __name__ == "__main__":
    main()
