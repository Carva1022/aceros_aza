import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask, g, session

from src.web import routes


class _Cursor:
    def __init__(self, users, roles):
        self.users = users
        self.roles = roles
        self.executed = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))

    def fetchall(self):
        if "FROM app_settings" in self.executed[-1][0]:
            return [("login_max_attempts", "3"), ("login_lock_minutes", "5")]
        if "FROM users u LEFT JOIN user_roles" in self.executed[-1][0]:
            return self.users
        return self.roles

    def close(self):
        pass


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, dictionary=False):
        del dictionary
        return self._cursor


class LoginAttemptsViewTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(
            __name__,
            template_folder=str(Path(__file__).resolve().parents[1] / "src" / "templates"),
        )
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)

    def test_admin_users_page_shows_failed_attempts_and_remaining_lock_time(self):
        users = [
            {
                "id": 7,
                "username": "locked_user",
                "active": True,
                "failed_login_attempts": 3,
                "locked_until": None,
                "is_locked": True,
                "lock_seconds": 125,
                "roles": "operator",
            },
            {
                "id": 8,
                "username": "unlocked_user",
                "active": True,
                "failed_login_attempts": 1,
                "locked_until": None,
                "is_locked": False,
                "lock_seconds": 0,
                "roles": "operator",
            },
            {
                "id": 9,
                "username": "expired_user",
                "active": True,
                "failed_login_attempts": 0,
                "locked_until": None,
                "is_locked": False,
                "lock_seconds": 0,
                "roles": "operator",
            },
        ]
        cursor = _Cursor(users, [{"id": 2, "name": "operator"}])
        connection = _Connection(cursor)

        with self.app.test_request_context("/admin/users"):
            session["user_id"] = 1
            g.user = {"id": 1, "username": "admin"}
            g.permissions = {"users.manage"}
            with patch.object(routes, "get_db", return_value=connection):
                response = routes.users_page()

        self.assertIn("3/3 fallidos", response)
        self.assertIn("Bloqueada · 3 min restantes", response)
        self.assertIn("1/3 fallidos", response)
        self.assertIn("Restantes: 2", response)
        self.assertIn("0/3 fallidos", response)
        self.assertIn("Restantes: 3", response)
        query = next(
            statement
            for statement, _ in cursor.executed
            if "FROM users u LEFT JOIN user_roles" in statement
        )
        self.assertIn("failed_login_attempts", query)
        self.assertIn("lock_seconds", query)


if __name__ == "__main__":
    unittest.main()
