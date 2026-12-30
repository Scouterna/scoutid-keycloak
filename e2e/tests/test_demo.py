"""Area: the demo service's own guard (demo/app.py). No stack is needed."""
import importlib.util
import pathlib
import unittest
from unittest import mock

APP = pathlib.Path(__file__).resolve().parents[2] / "demo" / "app.py"


class OnlyALocalKeycloak(unittest.TestCase):
    def test_another_host_is_left_alone(self):
        spec = importlib.util.spec_from_file_location("demo_app", APP)
        app = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(app)
        for url in ("https://id.example.test", "http://localhost.example.test:8080", "http://10.0.0.1:8380"):
            with mock.patch.object(app, "KC", url), mock.patch("urllib.request.urlopen") as urlopen:
                with self.assertRaises(SystemExit, msg=url):
                    app.configure()
                urlopen.assert_not_called()
