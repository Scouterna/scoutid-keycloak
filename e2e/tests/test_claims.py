"""Area: claims. What the ID token, access token and userinfo carry (see the provider README)."""
import json
import unittest

from .lib import A, D, Browser, reset_world

PROFILE_EMAIL_CLIENT = "e2e-profile-email-client"

EXPECTED_A = {
    "preferred_username": "9100001@scoutnet",
    "name": "Förälder A", "given_name": "Förälder", "family_name": "A",
    "birthdate": "1980-01-01", "locale": "sv", "scoutnet_member_no": "9100001",
    "email": "forelder.a@example.test", "scouterna_email": "forelder.a@scout.example.test",
    "primary_group_name": "Testkåren Alfa", "primary_group_no": "999",
}


class Claims(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        reset_world(f"{A[1]}@scoutnet", f"{D[1]}@scoutnet")
        cls.a = Browser().login_tokens(A)
        cls.d = Browser().login_tokens(D)

    def test_profile_email_and_group_claims_in_id_and_access_token(self):
        for kind in ("id", "at"):
            for claim, value in EXPECTED_A.items():
                with self.subTest(token=kind, claim=claim):
                    self.assertEqual(self.a[kind].get(claim), value)

    def test_sub_is_opaque(self):
        self.assertNotIn("9100001", self.a["id"]["sub"])
        self.assertEqual(self.a["id"]["sub"], self.a["at"]["sub"])

    def test_scopes_granted(self):
        for scope in ("openid", "profile", "email", "phone", "scoutnet-memberships"):
            self.assertIn(scope, self.a["at"]["scope"].split())

    def test_memberships_group_troop_and_roles(self):
        m = self.a["id"]["memberships"]
        group = m["groups"]["999"]
        self.assertEqual((group["name"], group["is_primary"]), ("Testkåren Alfa", True))
        self.assertEqual([(r["id"], r["key"]) for r in group["roles"]], [(121, "nomination_committee")])
        troop = m["troops"]["5001"]
        self.assertEqual(troop["groupId"], 999)
        self.assertEqual([(r["id"], r["key"]) for r in troop["roles"]], [(11, "leader")])

    def test_memberships_of_a_second_person(self):
        m = self.d["id"]["memberships"]
        self.assertEqual(m["groups"]["998"]["name"], "Testkåren Beta")
        self.assertEqual([r["key"] for r in m["groups"]["998"]["roles"]], ["group_leader"])
        self.assertEqual([r["key"] for r in m["troops"]["5101"]["roles"]], ["leader"])

    def test_group_emails_claim_is_an_object_if_present(self):
        self.assertIsInstance(self.a["id"].get("group_emails_json", {}), dict)

    def test_personnummer_is_never_in_a_token(self):
        self.assertNotIn(A[2], json.dumps(self.a["id"]) + json.dumps(self.a["at"]))
        self.assertNotIn("personnummer", self.a["id"])

    def test_userinfo_has_the_same_claims(self):
        status, info = Browser().userinfo(self.a["access_token"])
        self.assertEqual(status, 200)
        self.assertEqual(info["sub"], self.a["id"]["sub"])
        for claim, value in EXPECTED_A.items():
            with self.subTest(claim=claim):
                self.assertEqual(info.get(claim), value)
        self.assertIn("memberships", info)

    def test_userinfo_rejects_a_bad_token(self):
        status, _ = Browser().userinfo(self.a["access_token"] + "x")
        self.assertEqual(status, 401)


class ClientWithOnlyProfileAndEmail(unittest.TestCase):
    """The access token needs `sub` even when the client's scopes do not include `basic`."""

    def test_access_token_has_sub_and_the_profile_claims(self):
        reset_world(f"{A[1]}@scoutnet")
        t = Browser(PROFILE_EMAIL_CLIENT).login_tokens(A, scope="openid profile email")
        self.assertEqual(t["at"].get("sub"), t["id"]["sub"])
        self.assertEqual(t["at"]["email"], EXPECTED_A["email"])
        self.assertEqual(t["at"]["preferred_username"], EXPECTED_A["preferred_username"])
        self.assertNotIn("memberships", t["at"])
