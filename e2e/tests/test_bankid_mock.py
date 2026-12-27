"""Area: fake BankID. The fake identity provider the later e-ID tests will broker through."""
import json
import unittest

from .lib import KC, Browser, decode_jwt, kc_admin


class FakeBankId(unittest.TestCase):
    def test_idp_is_registered_in_the_scoutid_realm(self):
        idp = kc_admin("identity-provider/instances/bankid")
        self.assertEqual((idp["providerId"], idp["enabled"]), ("oidc", True))

    def test_fake_bankid_issues_personnummer_and_an_opaque_sub(self):
        status, _, body = Browser().request(
            f"{KC}/realms/fake-bankid/protocol/openid-connect/token",
            data=dict(grant_type="password", client_id="scoutid", client_secret="scoutid-secret",
                      username="forelder-a", password="forelder-a", scope="openid personnummer"))
        self.assertEqual(status, 200, body)
        claims = decode_jwt(json.loads(body)["id_token"])
        self.assertEqual(claims["personnummer"], "190001010001")
        self.assertNotEqual(claims["sub"], claims["personnummer"])
        self.assertEqual(claims["iss"], f"{KC}/realms/fake-bankid")
