import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from src.web import routes


class _Cursor:
    def __init__(self, user):
        self.user = user
        self.result = None
        self.settings = {
            "login_max_attempts": "3",
            "login_lock_minutes": "5",
        }

    def execute(self, statement, params=None):
        if "FROM app_settings" in statement:
            self.result = list(self.settings.items())
        elif statement.startswith("SELECT id, password_hash, active"):
            self.result = {
                **self.user,
                "is_locked": self.user["is_locked"],
                "lock_seconds": self.user["lock_seconds"],
            }
        elif "locked_until=datetime(" in statement:
            self.user["failed_login_attempts"] = params[0]
            self.user["locked_until"] = datetime(2026, 11, 1, 15, 5)
            self.user["is_locked"] = True
            self.user["lock_seconds"] = params[1] * 60
        elif "failed_login_attempts=0" in statement:
            self.user["failed_login_attempts"] = 0
            self.user["locked_until"] = None
            self.user["is_locked"] = False
            self.user["lock_seconds"] = 0
        else:
            self.user["failed_login_attempts"] = params[0]
            self.user["locked_until"] = None
            self.user["is_locked"] = False
            self.user["lock_seconds"] = 0

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result

    def close(self):
        pass


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, dictionary=False):
        return self._cursor


class _Transaction:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return False


class LoginLockoutTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(
            __name__,
            template_folder=str(Path(__file__).resolve().parents[1] / "src" / "templates"),
        )
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)
        self.user = {
            "id": 7,
            "password_hash": "hashed-password",
            "active": True,
            "failed_login_attempts": 0,
            "locked_until": None,
            "is_locked": False,
            "lock_seconds": 0,
        }
        self.cursor = _Cursor(self.user)
        self.connection = _Connection(self.cursor)

    def _login(self, password, password_is_valid=False):
        with self.app.test_request_context(
            "/login",
            method="POST",
            data={"username": "lucia", "password": password},
        ):
            with (
                patch.object(
                    routes,
                    "transaction",
                    return_value=_Transaction(self.connection),
                ),
                patch.object(
                    routes,
                    "check_password_hash",
                    return_value=password_is_valid,
                ) as verify,
            ):
                response = routes.login()
        return response, verify

    def test_locks_after_three_failed_attempts_and_blocks_further_checks(self):
        response, _ = self._login("wrong")
        self.assertIn("Intentos fallidos: 1 de 3. Le quedan 2 intento(s).", response)
        response, _ = self._login("wrong")
        self.assertIn("Intentos fallidos: 2 de 3. Le quedan 1 intento(s).", response)
        response, _ = self._login("wrong")

        self.assertEqual(self.user["failed_login_attempts"], 3)
        self.assertIn("Intentos fallidos: 3 de 3.", response)
        self.assertIn("bloqueada; espere 5 minutos", response)

        blocked_response, verify = self._login("correct", password_is_valid=True)
        self.assertIn("Cuenta bloqueada", blocked_response)
        verify.assert_not_called()
        self.assertEqual(self.user["failed_login_attempts"], 3)

    def test_expired_lock_starts_a_new_set_of_three_attempts(self):
        self.user.update(
            failed_login_attempts=3,
            locked_until=datetime(2026, 11, 1, 15, 0),
            is_locked=False,
            lock_seconds=0,
        )

        response, _ = self._login("wrong")

        self.assertIn("Intentos fallidos: 1 de 3.", response)
        self.assertEqual(self.user["failed_login_attempts"], 1)

    def test_successful_login_clears_previous_failures(self):
        self.user["failed_login_attempts"] = 2

        response, _ = self._login("correct", password_is_valid=True)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.user["failed_login_attempts"], 0)
        self.assertIsNone(self.user["locked_until"])

    def test_uses_admin_configured_attempt_count_and_lock_duration(self):
        self.cursor.settings.update(
            login_max_attempts="2",
            login_lock_minutes="10",
        )

        first_response, _ = self._login("wrong")
        second_response, _ = self._login("wrong")

        self.assertIn("Intentos fallidos: 1 de 2.", first_response)
        self.assertIn("bloqueada; espere 10 minutos", second_response)
        self.assertEqual(self.user["failed_login_attempts"], 2)

    def test_login_page_shows_shared_attempt_limit_below_password(self):
        response, _ = self._login("wrong")

        password_position = response.index('name="password"')
        hint_position = response.index('class="login-attempts-hint"')
        self.assertIn("Máximo", response[hint_position:])
        self.assertIn("3 intentos fallidos", response[hint_position:])
        button_position = response.index("Ingresar")
        self.assertLess(password_position, hint_position)
        self.assertLess(hint_position, button_position)


if __name__ == "__main__":
    unittest.main()
