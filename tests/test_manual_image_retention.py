import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask

from src.database.auth import bootstrap_admin
from src.database.connection import close_db, get_db, transaction
from src.database.models import inicializar_db
from src.web.routes import bp


class ManualImageRetentionTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        root = Path(self.temporary_directory.name)
        project = Path(__file__).resolve().parents[1]
        self.image_root = root / "images"
        self.image_path = Path("2026") / "12" / "inspection.png"
        image_file = self.image_root / self.image_path
        image_file.parent.mkdir(parents=True)
        image_file.write_bytes(b"test image")

        self.app = Flask(
            __name__,
            template_folder=str(project / "src" / "templates"),
            static_folder=str(project / "src" / "static"),
        )
        self.app.secret_key = "retention-test"
        self.app.config.update(
            DATABASE_PATH=root / "aza.sqlite3",
            IMAGE_DIR=self.image_root,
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
                    "(external_id, inspected_at, status, image_path) "
                    "VALUES (%s, %s, %s, %s)",
                    (
                        "retention-test-001",
                        "2026-12-13 12:00:00",
                        "accepted",
                        self.image_path.as_posix(),
                    ),
                )
                self.inspection_id = cursor.lastrowid
                cursor.close()

    def test_retire_image_keeps_inspection_and_logs_in_retention(self):
        client = self.app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = 1
            session["_csrf_token"] = "test-csrf-token"

        detail = client.get(f"/inspections/{self.inspection_id}")
        self.assertIn(b"Enviar imagen a Retenci\xc3\xb3n", detail.data)
        response = client.post(
            f"/inspections/{self.inspection_id}/retention",
            data={"_csrf_token": "test-csrf-token"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse((self.image_root / self.image_path).exists())
        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT status, image_path FROM inspections WHERE id=%s",
                (self.inspection_id,),
            )
            inspection = tuple(cursor.fetchone())
            self.assertEqual(inspection, ("accepted", None))
            cursor.execute(
                "SELECT inspection_id, image_path, deleted_by "
                "FROM deletion_log WHERE inspection_id=%s",
                (self.inspection_id,),
            )
            self.assertEqual(
                tuple(cursor.fetchone()),
                (self.inspection_id, self.image_path.as_posix(), 1),
            )
            cursor.close()

        retention = client.get("/admin/retention")
        self.assertEqual(retention.status_code, 200)
        self.assertIn(b"inspection.png", retention.data)


if __name__ == "__main__":
    unittest.main()
