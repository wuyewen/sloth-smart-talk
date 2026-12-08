"""验证启动环境和生产认证配置。"""

from __future__ import annotations

import base64
import os
import tempfile
import unittest
from pathlib import Path

from app.config.settings import SecuritySettings, Settings

TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode()


class SettingsValidationTests(unittest.TestCase):
    def setUp(self):
        self._environment = os.environ.copy()
        os.environ.pop("SMART_TALK_ENV", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._environment)

    def test_development_allows_anonymous_access(self):
        settings = Settings(environment="development")

        settings.validate_startup()

    def test_unknown_environment_is_rejected(self):
        settings = Settings(environment="staging")

        with self.assertRaisesRegex(RuntimeError, "SMART_TALK_ENV"):
            settings.validate_startup()

    def test_production_rejects_anonymous_access(self):
        settings = Settings(environment="production")

        with self.assertRaisesRegex(RuntimeError, "allow_anonymous"):
            settings.validate_startup()

    def test_production_rejects_missing_user_token(self):
        settings = Settings(
            environment="production",
            security=SecuritySettings(allow_anonymous=False),
        )

        with self.assertRaisesRegex(RuntimeError, "user token"):
            settings.validate_startup()

    def test_production_rejects_any_missing_configured_user_token(self):
        os.environ["SMART_TALK_ADMIN_TOKEN"] = "admin-token"
        settings = Settings(
            environment="production",
            security=SecuritySettings(
                allow_anonymous=False,
                users=[
                    {"user_id": "admin", "api_token": "admin-token"},
                    {"user_id": "reader", "api_token": ""},
                ],
            ),
        )

        with self.assertRaisesRegex(RuntimeError, "every configured user"):
            settings.validate_startup()

    def test_production_rejects_missing_current_encryption_key_id(self):
        os.environ["SMART_TALK_ADMIN_TOKEN"] = "admin-token"
        os.environ.pop("SMART_TALK_ENCRYPTION_KEY", None)
        os.environ["SMART_TALK_ENCRYPTION_KEYS"] = '{"old": "' + TEST_KEY + '"}'
        settings = Settings(
            environment="production",
            security=SecuritySettings(
                allow_anonymous=False,
                encryption_key_id="current",
                users=[{"user_id": "admin", "role": "admin", "api_token": "admin-token"}],
            ),
        )

        with self.assertRaisesRegex(RuntimeError, "current encryption key id"):
            settings.validate_startup()

    def test_production_rejects_unexpanded_user_token(self):
        os.environ.pop("SMART_TALK_ADMIN_TOKEN", None)
        settings = Settings.load(self._write_config(
            """
            environment: production
            security:
              allow_anonymous: false
              users:
                - user_id: admin
                  role: admin
                  api_token: ${SMART_TALK_ADMIN_TOKEN}
            """
        ))

        with self.assertRaisesRegex(RuntimeError, "user token"):
            settings.validate_startup()

    def test_production_requires_valid_encryption_key(self):
        os.environ["SMART_TALK_ADMIN_TOKEN"] = "admin-token"
        os.environ.pop("SMART_TALK_ENCRYPTION_KEY", None)
        settings = Settings.load(self._write_config(
            """
            environment: production
            security:
              allow_anonymous: false
              users:
                - user_id: admin
                  role: admin
                  api_token: ${SMART_TALK_ADMIN_TOKEN}
            """
        ))

        with self.assertRaisesRegex(RuntimeError, "encryption key"):
            settings.validate_startup()

    def test_production_accepts_valid_authentication_configuration(self):
        os.environ["SMART_TALK_ADMIN_TOKEN"] = "admin-token"
        os.environ["SMART_TALK_ENCRYPTION_KEY"] = TEST_KEY
        settings = Settings.load(self._write_config(
            """
            environment: production
            security:
              allow_anonymous: false
              users:
                - user_id: admin
                  username: admin
                  role: admin
                  api_token: ${SMART_TALK_ADMIN_TOKEN}
            """
        ))

        settings.validate_startup()

    def test_validation_error_does_not_include_token(self):
        secret = "admin-token-that-must-not-leak"
        os.environ["SMART_TALK_ADMIN_TOKEN"] = secret
        settings = Settings.load(self._write_config(
            """
            environment: production
            security:
              allow_anonymous: true
              users:
                - user_id: admin
                  api_token: ${SMART_TALK_ADMIN_TOKEN}
            """
        ))

        with self.assertRaises(RuntimeError) as raised:
            settings.validate_startup()
        self.assertNotIn(secret, str(raised.exception))

    def _write_config(self, content: str) -> Path:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        path = Path(temp_dir.name) / "config.yaml"
        path.write_text(content, encoding="utf-8")
        return path
