"""Area: the mock Scoutnet answers like the recordings of the real one (scoutnet-check.py, against the mock)."""
import os, pathlib, subprocess, sys, unittest

from .lib import A, SCOUTNET, mock

CHECK = pathlib.Path(__file__).resolve().parent.parent / "scoutnet-check.py"
CHILD = "9100005"   # barn-1; the fixtures give it the adult's password, as the real test accounts share one


class MockMatchesRecordings(unittest.TestCase):
    def test_status_codes_shapes_and_token_behaviour(self):
        mock("reset")
        env = dict(os.environ, SCOUTNET_TEST_ADULT_USERNAME=A[1], SCOUTNET_TEST_MINOR_USERNAME=CHILD,
                   SCOUTNET_TEST_PASSWORD=A[3])
        run = subprocess.run([sys.executable, "-I", CHECK, "--base", SCOUTNET], env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
