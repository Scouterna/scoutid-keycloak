"""Upgrade test, step 3: running the realm config again on the candidate changes nothing."""
import unittest

from .common import load, realm_export


class RealmConfigIsANoop(unittest.TestCase):
    def test_realm_is_unchanged(self):
        self.assertEqual(realm_export(), load()["realm_export"])
