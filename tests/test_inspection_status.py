import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask

from src.database.auth import bootstrap_admin
from src.database.connection import close_db, get_db, transaction
from src.database.models import inicializar_db
from src.web.routes import bp


class InspectionStatusTests(unittest.TestCase):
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
        self.app.secret_key = "inspection-status-test"
        self.app.config.update(
            DATABASE_PATH=root / "aza.sqlite3",
            IMAGE_DIR=root / "images",
            CAPTURE_OUTBOX_PATH=root / "capture-outbox.sqlite3",
        )
        self.app.register_blueprint(bp)
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()
            with transaction() as connection:
                bootstrap_admin(connection, "admin-test", "long-test-password")
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO inspections "
                    "(external_id, inspected_at, status, measured_angle) "
                    "VALUES (%s, %s, %s, %s)",
                    ("status-test-001", "2026-12-13 12:00:00", "accepted", 24.5),
                )
                self.inspection_id = cursor.lastrowid
                cursor.close()

    def test_admin_can_change_inspection_status(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = 1
            session["_csrf_token"] = "test-csrf-token"

        page = client.get(f"/inspections/{self.inspection_id}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Cambiar estado", page.data)

        response = client.post(
            f"/inspections/{self.inspection_id}/status",
            data={
                "_csrf_token": "test-csrf-token",
                "status": "rejected",
            },
        )

        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT status FROM inspections WHERE id=%s",
                (self.inspection_id,),
            )
            self.assertEqual(cursor.fetchone()[0], "rejected")
            cursor.close()


if __name__ == "__main__":
    unittest.main()
