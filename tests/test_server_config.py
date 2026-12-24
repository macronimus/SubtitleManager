import os
import unittest
from unittest import mock

try:
    from tests.support_runtime import configure_test_runtime
except ModuleNotFoundError:
    from support_runtime import configure_test_runtime

configure_test_runtime()

from backend.main import get_server_host, get_server_port


class ServerConfigTests(unittest.TestCase):
    def test_native_defaults_preserve_localhost_and_port_8000(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual("localhost", get_server_host())
            self.assertEqual(8000, get_server_port())

    def test_environment_values_override_defaults(self):
        with mock.patch.dict(os.environ, {"HOST": "0.0.0.0", "PORT": "8080"}, clear=True):
            self.assertEqual("0.0.0.0", get_server_host())
            self.assertEqual(8080, get_server_port())

    def test_invalid_host_is_rejected(self):
        with mock.patch.dict(os.environ, {"HOST": "   "}, clear=True):
            with self.assertRaisesRegex(ValueError, "HOST"):
                get_server_host()

    def test_invalid_port_is_rejected(self):
        for value in ("not-a-port", "0", "65536"):
            with self.subTest(value=value), mock.patch.dict(
                os.environ, {"PORT": value}, clear=True
            ):
                with self.assertRaisesRegex(ValueError, "PORT"):
                    get_server_port()


if __name__ == "__main__":
    unittest.main()
