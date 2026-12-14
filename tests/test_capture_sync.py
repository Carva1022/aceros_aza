import json
import sqlite3
import unittest
from contextlib import closing
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flask import Flask
from PIL import Image

from src.capture_sync import (
    enqueue_capture,
    pending_captures,
    sync_pending_captures,
)
from src.web import routes


class CaptureSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.app = Flask(__name__)
        self.app.config.update(
            TESTING=True,
            CAPTURE_API_KEY="test-api-key",
            CAPTURE_OUTBOX_PATH=root / "capture_outbox.sqlite3",
            IMAGE_DIR=root / "images",
            MAX_IMAGE_SIZE=1024 * 1024,
        )
        self.app.register_blueprint(routes.bp)

    def test_api_queues_capture_and_image_when_sqlite_is_unavailable(self):
        image_buffer = BytesIO()
        Image.new("RGB", (4, 4), (20, 80, 140)).save(image_buffer, format="PNG")
        payload = {
            "external_id": "capture-001",
            "recipe": "Producto A",
            "lot": "LOTE-001",
            "batch": "BATCH-001",
            "measured_angle": 24.5,
        }

        with patch.object(
            routes,
            "process_capture",
            side_effect=sqlite3.Error("SQLite is unavailable"),
        ), patch.object(self.app.logger, "warning"):
            response = self.app.test_client().post(
                "/api/inspections",
                headers={"X-API-Key": "test-api-key"},
                data={
                    "metadata": json.dumps(payload),
                    "image": (BytesIO(image_buffer.getvalue()), "capture.png"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 202)
        self.assertTrue(response.json["sync_pending"])
        pending = pending_captures(self.app.config["CAPTURE_OUTBOX_PATH"])
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["external_id"], "capture-001")
        self.assertEqual(pending[0]["payload"]["recipe"], "Producto A")
        stored_image = self.app.config["IMAGE_DIR"] / pending[0]["image_path"]
        self.assertTrue(stored_image.is_file())

    def test_background_sync_removes_capture_after_database_recovery(self):
        outbox_path = self.app.config["CAPTURE_OUTBOX_PATH"]
        enqueue_capture(
            outbox_path,
            "capture-002",
            {"external_id": "capture-002"},
            None,
        )

        with patch(
            "src.capture_sync.process_capture",
            return_value={"id": 8, "status": "accepted", "duplicate": False},
        ):
            sync_pending_captures(self.app)

        self.assertEqual(pending_captures(outbox_path), [])

    def test_api_keeps_normal_success_response_and_clears_outbox(self):
        payload = {
            "external_id": "capture-online",
            "recipe": "Producto A",
            "lot": "LOTE-001",
            "batch": "BATCH-001",
            "measured_angle": 24.5,
        }

        with patch.object(
            routes,
            "process_capture",
            return_value={"id": 8, "status": "accepted", "duplicate": False},
        ):
            response = self.app.test_client().post(
                "/api/inspections",
                headers={"X-API-Key": "test-api-key"},
                json=payload,
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["id"], 8)
        self.assertEqual(
            pending_captures(self.app.config["CAPTURE_OUTBOX_PATH"]),
            [],
        )

    def test_background_sync_keeps_capture_and_records_error_for_retry(self):
        outbox_path = self.app.config["CAPTURE_OUTBOX_PATH"]
        enqueue_capture(
            outbox_path,
            "capture-003",
            {"external_id": "capture-003"},
            None,
        )

        with patch(
            "src.capture_sync.process_capture",
            side_effect=sqlite3.Error("SQLite is unavailable"),
        ), patch("src.capture_sync.logger.exception"):
            sync_pending_captures(self.app)

        self.assertEqual(len(pending_captures(outbox_path)), 1)
        with closing(sqlite3.connect(outbox_path)) as connection:
            attempts, last_error = connection.execute(
                "SELECT attempts, last_error FROM capture_outbox "
                "WHERE external_id='capture-003'"
            ).fetchone()
        self.assertEqual(attempts, 1)
        self.assertIn("unavailable", last_error)


if __name__ == "__main__":
    unittest.main()
