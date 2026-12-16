"""
test_config_security.py (Owner: Member A)
========================================
Tests for APP_ENV and SECRET_KEY startup validation in config.py,
and namespace/salt separation between session cookies and QR tokens.
"""

import importlib
import os
import sys
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
import deps
from routers import allocation_router


class TestSecretKeySecurity(unittest.TestCase):
    """Verify APP_ENV and SECRET_KEY startup behavior without mutating global config state."""

    def tearDown(self):
        importlib.reload(config)

    def test_production_with_default_or_empty_key_raises(self):
        for bad_key in ("", "   ", config._DEFAULT_DEV_SECRET_KEY):
            with self.subTest(bad_key=bad_key):
                with (
                    patch("dotenv.load_dotenv"),
                    patch.dict(os.environ, {"APP_ENV": "production", "SECRET_KEY": bad_key}, clear=False),
                ):
                    with self.assertRaises(RuntimeError) as ctx:
                        importlib.reload(config)
                    self.assertIn("APP_ENV=production", str(ctx.exception))

        # Also test missing SECRET_KEY entirely in os.environ
        env_copy = os.environ.copy()
        env_copy["APP_ENV"] = "production"
        env_copy.pop("SECRET_KEY", None)
        with patch("dotenv.load_dotenv"), patch.dict(os.environ, env_copy, clear=True):
            with self.assertRaises(RuntimeError):
                importlib.reload(config)

    def test_production_with_custom_key_passes(self):
        custom = "prod-super-strong-random-key-value-987654321"
        with (
            patch("dotenv.load_dotenv"),
            patch.dict(os.environ, {"APP_ENV": "production", "SECRET_KEY": custom}, clear=False),
        ):
            importlib.reload(config)
            self.assertEqual(config.APP_ENV, "production")
            self.assertEqual(config.SECRET_KEY, custom)

    def test_development_default_works_and_logs_one_warning_without_key_value(self):
        env_copy = os.environ.copy()
        env_copy.pop("APP_ENV", None)
        env_copy.pop("SECRET_KEY", None)
        with (
            patch("dotenv.load_dotenv"),
            patch.dict(os.environ, env_copy, clear=True),
            self.assertLogs("config", level="WARNING") as cm,
        ):
            importlib.reload(config)
            self.assertEqual(config.APP_ENV, "development")
            self.assertEqual(config.SECRET_KEY, config._DEFAULT_DEV_SECRET_KEY)

        self.assertEqual(len(cm.output), 1)
        self.assertNotIn(config._DEFAULT_DEV_SECRET_KEY, cm.output[0])

    def test_session_and_qr_serializers_use_distinct_salts(self):
        qr_serializer = allocation_router._get_qr_serializer()
        self.assertEqual(deps.serializer.salt, b"session")
        self.assertEqual(qr_serializer.salt, b"allocation-qr")
        self.assertNotEqual(deps.serializer.salt, qr_serializer.salt)


if __name__ == "__main__":
    unittest.main()
