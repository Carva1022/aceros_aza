import unittest
from datetime import datetime
from unittest.mock import patch

from flask import Flask

from src.web import routes


class _Cursor:
    def __init__(self):
        self.statement = ""
        self.queries = []
        self.parameters = []

    def execute(self, statement, params=None):
        self.statement = statement
        self.queries.append(statement)
        self.parameters.append(params)

    def fetchone(self):
        if "SELECT id, username, active FROM users" in self.statement:
            return {"id": 7, "username": "tester", "active": True}
        return None

    def fetchall(self):
        if "JOIN users u ON u.id=i.operator_id" in self.statement:
            return [
                {
                    "operator": "ana",
                    "total": 4,
                    "accepted": 3,
                    "rejected": 1,
                    "review": 0,
                    "average_angle": 24.5,
                },
                {
                    "operator": "beto",
                    "total": 2,
                    "accepted": 1,
                    "rejected": 1,
                    "review": 0,
                    "average_angle": 25.0,
                },
            ]
        return []

    def close(self):
        pass


class _Connection:
    def __init__(self):
        self.cursor_instance = _Cursor()

    def cursor(self, **_kwargs):
        return self.cursor_instance


class OperatorComparisonTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(
            __name__,
            template_folder="../src/templates",
            static_folder="../src/static",
        )
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)
        self.connection = _Connection()

    def test_reports_show_operator_rates_and_order_by_approval(self):
        with (
            patch("src.web.routes.get_db", return_value=self.connection),
            patch("src.web.routes._permissions_for", return_value={"reports.read"}),
        ):
            client = self.app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = 7

            response = client.get("/reports")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Comparaci\xc3\xb3n de operadores", response.data)
        self.assertIn(b"ana", response.data)
        self.assertIn(b"75.0%", response.data)
        self.assertIn(b"beto", response.data)
        self.assertIn(b"50.0%", response.data)

        comparison_query = self.connection.cursor_instance.queries[-1]
        self.assertIn("GROUP BY u.id, u.username", comparison_query)
        self.assertIn("ORDER BY (SUM(i.status='accepted') * 1.0 / COUNT(*)) DESC", comparison_query)

    def test_shift_and_recipe_metrics_use_inclusive_selected_dates(self):
        with (
            patch("src.web.routes.get_db", return_value=self.connection),
            patch("src.web.routes._permissions_for", return_value={"reports.read"}),
        ):
            client = self.app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = 7

            response = client.get(
                "/reports?from=2026-12-01&to=2026-12-03"
            )

        self.assertEqual(response.status_code, 200)
        cursor = self.connection.cursor_instance
        metric_query = cursor.queries[-2]
        self.assertIn("i.inspected_at >= %s", metric_query)
        self.assertIn("i.inspected_at < %s", metric_query)
        self.assertEqual(
            cursor.parameters[-2],
            (
                datetime(2026, 12, 1),
                datetime(2026, 12, 4),
            ),
        )
        self.assertIn(b'value="2026-12-01"', response.data)
        self.assertIn(b'value="2026-12-03"', response.data)

    def test_reports_reject_invalid_or_reversed_date_ranges(self):
        with (
            patch("src.web.routes.get_db", return_value=self.connection),
            patch("src.web.routes._permissions_for", return_value={"reports.read"}),
        ):
            client = self.app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = 7

            invalid = client.get("/reports?from=not-a-date&to=2026-12-03")
            reversed_range = client.get(
                "/reports?from=2026-12-04&to=2026-12-03"
            )

        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(reversed_range.status_code, 400)


if __name__ == "__main__":
    unittest.main()
