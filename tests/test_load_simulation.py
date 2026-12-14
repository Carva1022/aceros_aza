import io
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from flask import Flask
from werkzeug.serving import WSGIRequestHandler, make_server

from src.database.connection import close_db, transaction
from src.database.models import inicializar_db
from src.load_simulation import (
    _read_references,
    run_isolated_simulation,
    run_simulation,
)
from src.web.routes import bp


class _QuietRequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


class LoadSimulationTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        root = Path(self.temporary_directory.name)
        self.database_path = root / "simulation.sqlite3"
        self.outbox_path = root / "capture-outbox.sqlite3"
        self.app = Flask(__name__)
        self.app.config.update(
            TESTING=True,
            SECRET_KEY="load-test",
            DATABASE_PATH=self.database_path,
            CAPTURE_API_KEY="test-api-key",
            CAPTURE_OUTBOX_PATH=self.outbox_path,
            IMAGE_DIR=root / "images",
            MAX_CONTENT_LENGTH=12 * 1024 * 1024,
            MAX_IMAGE_SIZE=10 * 1024 * 1024,
        )
        self.app.register_blueprint(bp)
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO recipes (name, min_angle, max_angle) VALUES (%s, %s, %s)",
                    ("RECETA-TEST", 20, 30),
                )
                cursor.execute("INSERT INTO lots (code) VALUES (%s)", ("LOTE-TEST",))
                lot_id = cursor.lastrowid
                cursor.execute(
                    "INSERT INTO batches (code, lot_id) VALUES (%s, %s)",
                    ("BATCH-TEST", lot_id),
                )
                cursor.close()

        self.server = make_server(
            "127.0.0.1",
            0,
            self.app,
            threaded=True,
            request_handler=_QuietRequestHandler,
        )
        self.server_thread = Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server_thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.api_url = (
            f"http://127.0.0.1:{self.server.server_port}/api/inspections"
        )

    def test_sends_to_active_api_and_removes_only_simulation_records(self):
        output = io.StringIO()
        self.assertEqual(
            _read_references(self.database_path),
            ("RECETA-TEST", "LOTE-TEST", "BATCH-TEST"),
        )

        result = run_simulation(
            request_count=6,
            workers=3,
            output=output,
            api_url=self.api_url,
            api_key="test-api-key",
            database_path=self.database_path,
            outbox_path=self.outbox_path,
        )

        self.assertEqual(result["completed"], 6)
        self.assertEqual(result["errors"], 0)
        self.assertEqual(result["status_counts"], {201: 6})
        self.assertEqual(result["cleanup"]["inspections"], 6)
        self.assertTrue(result["cleanup_complete"])
        self.assertIn("6 inspecciones", output.getvalue())
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM inspections WHERE shift_name='SIMULACION'"
            ).fetchone()[0]
        self.assertEqual(count, 0)

    def test_rejects_out_of_range_options_and_non_local_destinations(self):
        with self.assertRaisesRegex(ValueError, "--workers"):
            run_simulation(
                request_count=1,
                workers=65,
                output=io.StringIO(),
                api_key="test-api-key",
            )
        with self.assertRaisesRegex(ValueError, "local"):
            run_simulation(
                request_count=1,
                workers=1,
                output=io.StringIO(),
                api_url="https://example.com/api/inspections",
                api_key="test-api-key",
            )

    def test_isolated_simulation_uses_temporary_database(self):
        output = io.StringIO()

        result = run_isolated_simulation(
            request_count=3,
            workers=2,
            output=output,
        )

        self.assertEqual(result["completed"], 3)
        self.assertEqual(result["errors"], 0)
        self.assertEqual(result["status_counts"], {201: 3})
        self.assertTrue(result["cleanup_complete"])
        self.assertIn("base SQLite temporal", output.getvalue())


if __name__ == "__main__":
    unittest.main()
