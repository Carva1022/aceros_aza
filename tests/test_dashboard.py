import unittest
from unittest.mock import patch

from flask import Flask

from src.web import routes


class _DashboardCursor:
    def __init__(self):
        self.row = None
        self.rows = []
        self.queries = []

    def execute(self, query, _params=None):
        self.queries.append(query)
        if "SELECT id, username, active FROM users" in query:
            self.row = {"id": 7, "username": "tester", "active": True}
        elif "COUNT(*) AS total" in query:
            self.row = {
                "total": 5,
                "accepted": 2,
                "rejected": 1,
                "review": 2,
            }

    def fetchone(self):
        return self.row

    def fetchall(self):
        return self.rows

    def close(self):
        pass


class _DashboardConnection:
    def __init__(self):
        self.cursor_instance = _DashboardCursor()

    def cursor(self, **_kwargs):
        return self.cursor_instance


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(
            __name__,
            template_folder="../src/templates",
            static_folder="../src/static",
        )
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)
        self.connection = _DashboardConnection()

    def test_summary_displays_all_inspection_results(self):
        with (
            patch("src.web.routes.get_db", return_value=self.connection),
            patch("src.web.routes._permissions_for", return_value={"inspections.read"}),
        ):
            client = self.app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = 7

            response = client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"sin l\xc3\xadmite de fecha", response.data)
        self.assertIn(b"<strong>5</strong>", response.data)
        self.assertIn(b"<strong class=\"good\">2</strong>", response.data)
        self.assertIn(b"<strong class=\"bad\">1</strong>", response.data)
        self.assertIn(b"En revisi\xc3\xb3n", response.data)
        self.assertIn(b"<strong class=\"review\">2</strong>", response.data)
        self.assertIn("SUM(status='review')", self.connection.cursor_instance.queries[1])


if __name__ == "__main__":
    unittest.main()
