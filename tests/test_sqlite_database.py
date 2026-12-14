import sqlite3
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from flask import Flask

from src.database.auth import bootstrap_admin
from src.database.connection import close_db, get_db, transaction
from src.database.models import inicializar_db
from src.capture_sync import process_capture
from src.web import routes


class SQLiteDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.database_path = Path(self.temporary_directory.name) / "aza.sqlite3"
        self.app = Flask(__name__)
        self.app.config["DATABASE_PATH"] = self.database_path
        self.app.teardown_appcontext(close_db)

    def test_login_and_dashboard_run_on_sqlite(self):
        self.app.secret_key = "test-secret"
        self.app.template_folder = str(
            Path(__file__).resolve().parents[1] / "src" / "templates"
        )
        self.app.register_blueprint(routes.bp)
        with self.app.app_context():
            inicializar_db()
            with transaction() as connection:
                bootstrap_admin(connection, "admin", "long-test-password")

        client = self.app.test_client()
        login_page = client.get("/login")
        self.assertEqual(login_page.status_code, 200)
        with client.session_transaction() as session:
            csrf_token = session["_csrf_token"]
        response = client.post(
            "/login",
            data={
                "username": "admin",
                "password": "long-test-password",
                "_csrf_token": csrf_token,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/")
        self.assertEqual(client.get("/").status_code, 200)
        self.assertEqual(client.get("/admin/users").status_code, 200)
        self.assertEqual(client.get("/admin/roles").status_code, 200)

    def test_initialization_is_idempotent_and_database_persists(self):
        with self.app.app_context():
            inicializar_db()
            inicializar_db()
            cursor = get_db().cursor(dictionary=True)
            cursor.execute("SELECT id, name FROM roles WHERE name=%s", ("admin",))
            admin_role = cursor.fetchone()
            self.assertEqual(admin_role["name"], "admin")
            cursor.execute(
                "SELECT setting_value FROM app_settings WHERE setting_key=%s",
                ("login_max_attempts",),
            )
            self.assertEqual(cursor.fetchone()["setting_value"], "3")
            cursor.close()

            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
                    ("persisted-user", "hash"),
                )
                user_id = cursor.lastrowid
                cursor.execute(
                    "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                    (user_id, admin_role["id"]),
                )
                cursor.close()

        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute("SELECT username FROM users WHERE id=%s", (user_id,))
            self.assertEqual(cursor.fetchone()[0], "persisted-user")
            cursor.close()
        self.assertTrue(self.database_path.is_file())

    def test_foreign_keys_are_enforced(self):
        with self.app.app_context():
            inicializar_db()
            with self.assertRaises(sqlite3.IntegrityError):
                with transaction() as connection:
                    cursor = connection.cursor()
                    cursor.execute(
                        "INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)",
                        (999, 999),
                    )

    def test_mysql_compatibility_queries_and_capture_processing(self):
        with self.app.app_context():
            inicializar_db()
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO recipes (name, min_angle, max_angle) VALUES (%s, %s, %s)",
                    ("R-01", 8.0, 12.0),
                )
                cursor.execute("INSERT INTO lots (code) VALUES (%s)", ("L-01",))
                lot_id = cursor.lastrowid
                cursor.execute(
                    "INSERT INTO batches (code, lot_id) VALUES (%s, %s)",
                    ("BATCH-0001", lot_id),
                )
                cursor.execute(
                    "SELECT COALESCE(MAX(CAST(SUBSTRING(code, 7) AS INTEGER)), 0) "
                    "FROM batches WHERE code REGEXP '^BATCH-[0-9]+$'"
                )
                self.assertEqual(cursor.fetchone()[0], 1)
                cursor.execute(
                    "SELECT GREATEST(TIMESTAMPDIFF('SECOND', %s, %s), 0)",
                    (datetime.now(), datetime.now() + timedelta(minutes=2)),
                )
                self.assertGreater(cursor.fetchone()[0], 0)
                cursor.close()

            payload = {
                "external_id": "capture-sqlite-001",
                "inspected_at": "2026-11-17T10:00:00",
                "recipe": "R-01",
                "lot": "L-01",
                "batch": "BATCH-0001",
                "measured_angle": 10.2,
            }
            first = process_capture(payload, None)
            duplicate = process_capture(payload, None)
            self.assertEqual(first["status"], "accepted")
            self.assertFalse(first["duplicate"])
            self.assertTrue(duplicate["duplicate"])
            self.assertEqual(first["id"], duplicate["id"])


if __name__ == "__main__":
    unittest.main()
