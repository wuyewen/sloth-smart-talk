"""验证认证接口的匿名、Bearer Token 与 HttpOnly Cookie 行为。"""

from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.api import app
from app.config.settings import SecuritySettings, settings
from app.database.engine import reset_engine_for_tests

TEST_KEY = base64.urlsafe_b64encode(b"0123456789abcdef0123456789abcdef").decode()
HEADERS = {"sec-fetch-site": "same-origin"}


class AuthenticationApiTests(unittest.TestCase):
    def setUp(self):
        self._original_environment = settings.environment
        self._original_security = settings.security
        self._original_driver = settings.database.driver
        self._original_path = settings.database.path
        self.temp_dir = tempfile.TemporaryDirectory()
        settings.environment = "development"
        settings.security = SecuritySettings(allow_anonymous=True)
        settings.database.driver = "sqlite"
        settings.database.path = str(Path(self.temp_dir.name) / "auth.db")
        reset_engine_for_tests()

    def tearDown(self):
        settings.environment = self._original_environment
        settings.security = self._original_security
        settings.database.driver = self._original_driver
        settings.database.path = self._original_path
        reset_engine_for_tests()
        self.temp_dir.cleanup()

    def test_development_mode_returns_local_anonymous_admin(self):
        with TestClient(app) as client:
            response = client.get("/api/auth/me", headers=HEADERS)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "user_id": "local-user",
            "username": "local",
            "role": "admin",
        })

    def test_configured_token_requires_authentication(self):
        settings.security = SecuritySettings(
            allow_anonymous=False,
            users=[{"user_id": "admin", "username": "admin", "role": "admin", "api_token": "admin-token"}],
        )
        with TestClient(app) as client:
            missing = client.get("/api/auth/me", headers=HEADERS)
            invalid = client.get(
                "/api/auth/me",
                headers={**HEADERS, "Authorization": "Bearer invalid"},
            )
            valid = client.get(
                "/api/auth/me",
                headers={**HEADERS, "Authorization": "Bearer admin-token"},
            )

        self.assertEqual(missing.status_code, 401)
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(valid.status_code, 200)
        self.assertEqual(valid.json()["user_id"], "admin")

    def test_login_sets_httponly_cookie(self):
        settings.security = SecuritySettings(
            allow_anonymous=False,
            users=[{"user_id": "admin", "role": "admin", "api_token": "admin-token"}],
        )
        with TestClient(app) as client:
            login = client.post(
                "/api/auth/login",
                headers=HEADERS,
                json={"token": "admin-token"},
            )
            profile = client.get("/api/auth/me", headers=HEADERS)

        self.assertEqual(login.status_code, 200)
        self.assertIn("sloth_session=", login.headers["set-cookie"])
        self.assertIn("HttpOnly", login.headers["set-cookie"])
        self.assertEqual(profile.status_code, 200)

    def test_production_auth_failure_happens_before_database_initialization(self):
        settings.environment = "production"
        settings.security = SecuritySettings(allow_anonymous=True)
        with patch("app.api.init_db") as init_db:
            with self.assertRaisesRegex(RuntimeError, "allow_anonymous"):
                with TestClient(app):
                    pass

        init_db.assert_not_called()
