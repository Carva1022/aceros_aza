import json
import sqlite3
import unittest
from contextlib import closing
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from src.capture_client import (
    CaptureClientError,
    CaptureOutbox,
    sync_once,
)


class CaptureClientTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        root = Path(self.temp_dir.name)
        self.outbox = CaptureOutbox(root / "capture-client.sqlite3")
        self.image_path = root / "synthetic.png"
        self.image_data = b"\x89PNG\r\n\x1a\nsynthetic-test-image"
        self.image_path.write_bytes(self.image_data)

    def _metadata(self, external_id="capture-client-001"):
        return {
            "external_id": external_id,
            "recipe": "PRUEBA_VISUAL",
            "lot": "LOTE-PRUEBA-2026",
            "batch": "BATCH-PRUEBA-001",
            "measured_angle": 24.5,
        }

    def _server(self, status_code=201, response=None):
        received = []
        result = response or {
            "id": 17,
            "status": "accepted",
            "duplicate": False,
        }

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                request_body = self.rfile.read(length)
                message = BytesParser(policy=policy.default).parsebytes(
                    b"Content-Type: "
                    + self.headers["Content-Type"].encode("ascii")
                    + b"\r\nMIME-Version: 1.0\r\n\r\n"
                    + request_body
                )
                parts = {
                    part.get_param("name", header="content-disposition"): part
                    for part in message.iter_parts()
                }
                metadata_part = parts["metadata"]
                metadata = json.loads(metadata_part.get_content())
                image_part = parts.get("image")
                received.append(
                    {
                        "api_key": self.headers.get("X-API-Key"),
                        "metadata": metadata,
                        "image_data": image_part.get_payload(decode=True)
                        if image_part
                        else None,
                    }
                )
                body = json.dumps(result).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _format, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/api/inspections", received

    def test_queue_keeps_metadata_and_image_bytes_persistently(self):
        self.outbox.enqueue(self._metadata(), self.image_path)

        reopened = CaptureOutbox(self.outbox.path)
        pending = reopened.pending()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["payload"], self._metadata())
        self.assertEqual(pending[0]["image_data"], self.image_data)
        self.assertEqual(reopened.count(), 1)

    def test_sync_sends_metadata_and_image_and_removes_acknowledged_record(self):
        self.outbox.enqueue(self._metadata(), self.image_path)
        api_url, received = self._server()

        result = sync_once(self.outbox, api_url, "test-secret")

        self.assertEqual(result, {"sent": 1, "failed": 0, "pending": 0})
        self.assertEqual(received[0]["api_key"], "test-secret")
        self.assertEqual(received[0]["metadata"], self._metadata())
        self.assertEqual(received[0]["image_data"], self.image_data)

    def test_server_202_is_acknowledged_only_when_server_queued_capture(self):
        self.outbox.enqueue(self._metadata())
        api_url, _received = self._server(
            status_code=202,
            response={
                "external_id": "capture-client-001",
                "status": "queued",
                "sync_pending": True,
            },
        )

        result = sync_once(self.outbox, api_url, "test-secret")

        self.assertEqual(result, {"sent": 1, "failed": 0, "pending": 0})

    def test_http_validation_error_leaves_capture_queued(self):
        self.outbox.enqueue(self._metadata())
        api_url, _received = self._server(
            status_code=422,
            response={"error": "Lote inválido"},
        )

        result = sync_once(self.outbox, api_url, "test-secret")

        self.assertEqual(result, {"sent": 0, "failed": 1, "pending": 1})
        with closing(sqlite3.connect(self.outbox.path)) as connection:
            attempts, last_error = connection.execute(
                "SELECT attempts, last_error FROM capture_outbox"
            ).fetchone()
        self.assertEqual(attempts, 1)
        self.assertIn("HTTP 422", last_error)

    def test_unavailable_server_leaves_capture_queued_for_retry(self):
        self.outbox.enqueue(self._metadata())
        server = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        api_url = f"http://127.0.0.1:{server.server_port}/api/inspections"
        server.server_close()

        result = sync_once(self.outbox, api_url, "test-secret", timeout=1)

        self.assertEqual(result, {"sent": 0, "failed": 1, "pending": 1})

    def test_duplicate_external_id_is_not_overwritten(self):
        self.outbox.enqueue(self._metadata(), self.image_path)

        with self.assertRaisesRegex(CaptureClientError, "Ya hay una captura"):
            self.outbox.enqueue(
                self._metadata(),
                self.image_path,
            )
        self.assertEqual(self.outbox.count(), 1)

    def test_sync_requires_api_key(self):
        with self.assertRaisesRegex(CaptureClientError, "AZA_CAPTURE_API_KEY"):
            sync_once(self.outbox, "https://example.invalid/api/inspections", "")


if __name__ == "__main__":
    unittest.main()
