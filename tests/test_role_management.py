import unittest
from unittest.mock import patch

from flask import Flask, g, session

from src.web import routes


class _Cursor:
    def __init__(self, role_name, assigned_users):
        self.role_name = role_name
        self.assigned_users = assigned_users
        self.result = None
        self.executed = []

    def execute(self, statement, params=None):
        self.executed.append((statement, params))
        if "SELECT name FROM roles" in statement:
            self.result = (self.role_name,)
        elif "SELECT COUNT(*) FROM user_roles" in statement:
            self.result = (self.assigned_users,)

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

    def __exit__(self, exc_type, _exc_value, _traceback):
        return False


class RoleDeletionTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)

    def _delete_role(self, role_name, assigned_users=0):
        cursor = _Cursor(role_name, assigned_users)
        connection = _Connection(cursor)
        with self.app.test_request_context(
            "/admin/roles/42/delete",
            method="POST",
        ):
            session["user_id"] = 1
            g.permissions = {"roles.manage"}
            with (
                patch.object(routes, "get_db", return_value=connection),
                patch.object(routes, "transaction", return_value=_Transaction(connection)),
                patch.object(routes, "flash") as flash,
            ):
                response = routes.delete_role(42)
                message = flash.call_args.args[0]
        return response, message, cursor.executed

    def test_deletes_unassigned_custom_role(self):
        response, message, queries = self._delete_role("quality_auditor")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(message, "Rol eliminado.")
        self.assertTrue(any("DELETE FROM roles WHERE id=%s" in query for query, _ in queries))

    def test_prevents_deleting_builtin_role(self):
        response, message, queries = self._delete_role("supervisor")

        self.assertEqual(response.status_code, 302)
        self.assertIn("roles base", message)
        self.assertFalse(any("DELETE FROM roles WHERE id=%s" in query for query, _ in queries))

    def test_prevents_deleting_role_assigned_to_users(self):
        response, message, queries = self._delete_role("quality_auditor", assigned_users=2)

        self.assertEqual(response.status_code, 302)
        self.assertIn("asignado a 2 usuario(s)", message)
        self.assertFalse(any("DELETE FROM roles WHERE id=%s" in query for query, _ in queries))


if __name__ == "__main__":
    unittest.main()
