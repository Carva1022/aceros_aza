import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask

from src.database.auth import bootstrap_admin
from src.database.connection import close_db, transaction
from src.database.models import inicializar_db
from src.web.routes import bp


class ReportDateFilterTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        root = Path(self.temporary_directory.name)
        project = Path(__file__).resolve().parents[1]
        self.app = Flask(
            __name__,
            template_folder=str(project / "src" / "templates"),
            static_folder=str(project / "src" / "static"),
        )
        self.app.secret_key = "report-date-test"
        self.app.config["DATABASE_PATH"] = root / "reports.sqlite3"
        self.app.register_blueprint(bp)
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()
            with transaction() as connection:
                bootstrap_admin(connection, "report-admin", "long-test-password")
                cursor = connection.cursor()
                for external_id, inspected_at in (
                    ("report-start", "2026-12-03 00:00:00"),
                    ("report-end", "2026-12-03 23:59:59"),
                    ("report-after", "2026-12-04 00:00:00"),
                ):
                    cursor.execute(
                        "INSERT INTO inspections "
                        "(external_id, inspected_at, shift_name, status, measured_angle) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        (external_id, inspected_at, "Noche", "accepted", 24.5),
                    )
                cursor.close()

    def test_selected_end_date_includes_the_entire_day(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = 1

        response = client.get("/reports?from=2026-12-03&to=2026-12-03")

        self.assertEqual(response.status_code, 200)
        content = response.get_data(as_text=True)
        self.assertIn("2026-12-03", content)
        self.assertNotIn("2026-12-04", content)
        self.assertIn("<td>2</td>", content)
        self.assertIn('id="reports-live-status"', content)
        self.assertIn("reports_live.js", content)


if __name__ == "__main__":
    unittest.main()
