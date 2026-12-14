import unittest
from unittest.mock import patch

from flask import Flask, g, session

from src.web import routes


class _Cursor:
    def __init__(self, observations=0):
        self.observations = observations
        self.result = None
        self.executed = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        if "SELECT id FROM users" in statement:
            self.result = (42,)
        elif "SELECT COUNT(*) FROM observations" in statement:
            self.result = (self.observations,)

    def fetchone(self):
        return self.result

    def close(self):
        pass


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


class _Transaction:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return False


class UserDeletionTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)

    def _delete_user(self, user_id=42, observations=0, current_user_id=1):
        cursor = _Cursor(observations)
        connection = _Connection(cursor)
        with self.app.test_request_context(
            f"/admin/users/{user_id}/delete",
            method="POST",
        ):
            session["user_id"] = current_user_id
            g.user = {"id": current_user_id}
            g.permissions = {"users.manage"}
            with (
                patch.object(routes, "transaction", return_value=_Transaction(connection)),
                patch.object(routes, "flash") as flash,
            ):
                response = routes.delete_user(user_id)
                message = flash.call_args.args[0]
        return response, message, cursor.executed

    def test_deletes_user_without_observations(self):
        response, message, queries = self._delete_user()

        self.assertEqual(response.status_code, 302)
        self.assertIn("Usuario borrado.", message)
        self.assertTrue(any("DELETE FROM users WHERE id=%s" in query for query, _ in queries))

    def test_preserves_user_with_observations(self):
        response, message, queries = self._delete_user(observations=1)

        self.assertEqual(response.status_code, 302)
        self.assertIn("tiene observaciones registradas", message)
        self.assertFalse(any("DELETE FROM users WHERE id=%s" in query for query, _ in queries))

    def test_prevents_deleting_current_user(self):
        response, message, queries = self._delete_user(user_id=1, current_user_id=1)

        self.assertEqual(response.status_code, 302)
        self.assertIn("No puede borrar su propia cuenta.", message)
        self.assertEqual(queries, [])


if __name__ == "__main__":
    unittest.main()
