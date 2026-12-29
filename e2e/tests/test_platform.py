"""Area: the realm as every service meets it."""
import json
import unittest
import urllib.error
import urllib.request

from .lib import A, KC, OIDC, Browser, kc_admin, reset_world


class Platform(unittest.TestCase):
    def test_the_realm_every_service_relies_on(self):
        """One login flow for every service, guardian login only where it is asked for, the version endpoint, and no
        token exchange."""
        reset_world(f"{A[1]}@scoutnet")
        self.assertEqual(kc_admin("")["browserFlow"], "ScoutID login")
        flows = {f["alias"] for f in kc_admin("authentication/flows")}
        self.assertFalse(flows & {"ScoutID browser login", "ScoutID self only", "ScoutID account chooser"}, flows)
        overridden = [c["clientId"] for c in kc_admin("clients") if c.get("authenticationFlowBindingOverrides")]
        self.assertEqual(overridden, ["security-admin-console"])

        scope = "scoutid-guardian-login"
        self.assertIn(scope, [s["name"] for s in kc_admin("client-scopes")])
        self.assertNotIn(scope, [s["name"] for s in kc_admin("default-default-client-scopes")])

        with urllib.request.urlopen(f"{KC}/realms/scoutid/scoutid/version") as r:
            self.assertEqual(r.status, 200)
            self.assertIn("application/json", r.headers["Content-Type"])
            body = json.load(r)
        self.assertEqual(list(body), ["version"])
        self.assertTrue(body["version"], "set from the release tag by the image; 'unknown' without")
        with self.assertRaises(urllib.error.HTTPError) as unknown:
            urllib.request.urlopen(f"{KC}/realms/nope/scoutid/version")
        self.assertEqual(unknown.exception.code, 404)

        b = Browser("e2e-exchange-client")
        b.scope, b.secret = "openid profile email", {"client_secret": "e2e-exchange-secret"}
        t = b.login_tokens(A)
        status, _, body = b.request(f"{OIDC}/token", data=dict(
            grant_type="urn:ietf:params:oauth:grant-type:token-exchange", client_id=b.client,
            subject_token=t["access_token"], subject_token_type="urn:ietf:params:oauth:token-type:access_token",
            **b.secret))
        self.assertEqual((status, json.loads(body).get("error")), (400, "invalid_request"), body)
