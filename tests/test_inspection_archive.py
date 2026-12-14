import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask

from src.database.auth import bootstrap_admin
from src.database.connection import close_db, get_db, transaction
from src.database.models import inicializar_db
from src.web.routes import bp


class InspectionArchiveTests(unittest.TestCase):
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
        self.app.secret_key = "inspection-archive-test"
        self.app.config.update(
            DATABASE_PATH=root / "aza.sqlite3",
            IMAGE_DIR=root / "images",
            CAPTURE_OUTBOX_PATH=root / "capture-outbox.sqlite3",
        )
        self.app.register_blueprint(bp)
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()
            inspected_at = datetime.now().isoformat(sep=" ")
            with transaction() as connection:
                bootstrap_admin(connection, "archive-admin", "long-test-password")
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO inspections "
                    "(external_id, inspected_at, shift_name, status, measured_angle) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        "archive-test-001",
                        inspected_at,
                        "ARCHIVE-SHIFT",
                        "accepted",
                        24.5,
                    ),
                )
                self.archived_id = cursor.lastrowid
                cursor.execute(
                    "INSERT INTO inspections "
                    "(external_id, inspected_at, shift_name, status, measured_angle) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        "active-test-001",
                        inspected_at,
                        "ACTIVE-SHIFT",
                        "accepted",
                        24.5,
                    ),
                )
                self.active_id = cursor.lastrowid
                cursor.execute(
                    "INSERT INTO events (inspection_id, event_type, message) "
                    "VALUES (%s, %s, %s)",
                    (self.archived_id, "test", "archived-event"),
                )
                cursor.execute(
                    "INSERT INTO events (inspection_id, event_type, message) "
                    "VALUES (%s, %s, %s)",
                    (self.active_id, "test", "active-event"),
                )
                cursor.close()

        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user_id"] = 1
            session["_csrf_token"] = "archive-csrf-token"

    def _active_inspection_list(self):
        return self.client.get("/inspections").get_data(as_text=True)

    def test_archive_hides_inspection_and_restore_returns_it_to_active_views(self):
        detail = self.client.get(f"/inspections/{self.archived_id}")
        self.assertIn("Enviar inspección a Retención", detail.get_data(as_text=True))

        response = self.client.post(
            f"/inspections/{self.archived_id}/archive",
            data={"_csrf_token": "archive-csrf-token"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin/retention")

        active_list = self._active_inspection_list()
        self.assertNotIn(f'href="/inspections/{self.archived_id}"', active_list)
        self.assertIn(f'href="/inspections/{self.active_id}"', active_list)
        reports = self.client.get("/reports").get_data(as_text=True)
        self.assertNotIn("ARCHIVE-SHIFT", reports)
        self.assertIn("ACTIVE-SHIFT", reports)
        events = self.client.get("/events").get_data(as_text=True)
        self.assertNotIn("archived-event", events)
        self.assertIn("active-event", events)

        retention = self.client.get("/admin/retention")
        retention_content = retention.get_data(as_text=True)
        self.assertIn("archive-test-001", retention_content)
        self.assertIn("Restaurar", retention_content)
        self.assertIn("Restaurar seleccionadas", retention_content)
        self.assertIn("Eliminar seleccionadas", retention_content)
        self.assertIn('name="inspection_ids"', retention_content)
        archived_detail = self.client.get(f"/inspections/{self.archived_id}")
        archived_content = archived_detail.get_data(as_text=True)
        self.assertIn("está archivada en Retención", archived_content)
        self.assertNotIn("Cambiar estado", archived_content)

        restored = self.client.post(
            f"/admin/retention/inspections/{self.archived_id}/restore",
            data={"_csrf_token": "archive-csrf-token"},
        )
        self.assertEqual(restored.status_code, 302)
        active_list = self._active_inspection_list()
        self.assertIn(f'href="/inspections/{self.archived_id}"', active_list)
        reports = self.client.get("/reports").get_data(as_text=True)
        self.assertIn("ARCHIVE-SHIFT", reports)

        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT archived_at FROM inspections WHERE id=%s",
                (self.archived_id,),
            )
            self.assertIsNone(cursor.fetchone()[0])
            cursor.execute(
                "SELECT action FROM inspection_retention_log "
                "WHERE inspection_id=%s ORDER BY id",
                (self.archived_id,),
            )
            self.assertEqual(
                [row[0] for row in cursor.fetchall()],
                ["archived", "restored"],
            )
            cursor.close()

    def test_archived_inspection_can_be_deleted_with_audit_preserved(self):
        self.client.post(
            f"/inspections/{self.archived_id}/archive",
            data={"_csrf_token": "archive-csrf-token"},
        )

        response = self.client.post(
            f"/admin/retention/inspections/{self.archived_id}/delete",
            data={"_csrf_token": "archive-csrf-token"},
        )

        self.assertEqual(response.status_code, 302)
        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT id FROM inspections WHERE id=%s",
                (self.archived_id,),
            )
            self.assertIsNone(cursor.fetchone())
            cursor.execute(
                "SELECT action, external_id FROM inspection_retention_log "
                "WHERE external_id=%s ORDER BY id",
                ("archive-test-001",),
            )
            self.assertEqual(
                [tuple(row) for row in cursor.fetchall()],
                [
                    ("archived", "archive-test-001"),
                    ("deleted", "archive-test-001"),
                ],
            )
            cursor.close()

        retention = self.client.get("/admin/retention").get_data(as_text=True)
        self.assertNotIn(f'href="/inspections/{self.archived_id}"', retention)
        self.assertIn("archive-test-001", retention)
        self.assertIn("Eliminada", retention)

    def test_bulk_restore_and_delete_only_apply_to_selected_archived_inspections(self):
        with self.app.app_context():
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO inspections "
                    "(external_id, inspected_at, shift_name, status, measured_angle) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (
                        "bulk-test-001",
                        datetime.now().isoformat(sep=" "),
                        "BULK-SHIFT",
                        "accepted",
                        24.5,
                    ),
                )
                bulk_id = cursor.lastrowid
                cursor.close()

        for inspection_id in (self.archived_id, bulk_id):
            self.client.post(
                f"/inspections/{inspection_id}/archive",
                data={"_csrf_token": "archive-csrf-token"},
            )

        restored = self.client.post(
            "/admin/retention/inspections/bulk",
            data={
                "_csrf_token": "archive-csrf-token",
                "action": "restore",
                "inspection_ids": [str(self.archived_id), str(self.active_id)],
            },
        )
        self.assertEqual(restored.status_code, 302)

        deleted = self.client.post(
            "/admin/retention/inspections/bulk",
            data={
                "_csrf_token": "archive-csrf-token",
                "action": "delete",
                "inspection_ids": [str(bulk_id), str(self.active_id)],
            },
        )
        self.assertEqual(deleted.status_code, 302)

        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT archived_at FROM inspections WHERE id=%s",
                (self.archived_id,),
            )
            self.assertIsNone(cursor.fetchone()[0])
            cursor.execute(
                "SELECT id FROM inspections WHERE id=%s",
                (bulk_id,),
            )
            self.assertIsNone(cursor.fetchone())
            cursor.execute(
                "SELECT archived_at FROM inspections WHERE id=%s",
                (self.active_id,),
            )
            self.assertIsNone(cursor.fetchone()[0])
            cursor.close()


if __name__ == "__main__":
    unittest.main()
