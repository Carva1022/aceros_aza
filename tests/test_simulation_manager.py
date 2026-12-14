import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flask import Flask

from src.database.connection import close_db, get_db
from src.database.models import inicializar_db
from src.simulation_manager import SimulationManager


class SimulationManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        root = Path(self.temporary_directory.name)
        self.app = Flask(__name__)
        self.app.config.update(
            TESTING=True,
            SECRET_KEY="simulation-test",
            DATABASE_PATH=root / "simulation.sqlite3",
            CAPTURE_OUTBOX_PATH=root / "capture-outbox.sqlite3",
            IMAGE_DIR=root / "images",
            MAX_CONTENT_LENGTH=12 * 1024 * 1024,
            MAX_IMAGE_SIZE=10 * 1024 * 1024,
        )
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()

    def _wait_until_finished(self, manager):
        deadline = time.monotonic() + 10
        state = manager.snapshot()
        while state["status"] in {"running", "stopping"}:
            if time.monotonic() >= deadline:
                self.fail("La simulación no terminó a tiempo.")
            time.sleep(0.02)
            state = manager.snapshot()
        return state

    def test_saves_simulation_captures_and_seeds_missing_references(self):
        manager = SimulationManager()

        manager.start(self.app, request_count=5, workers=2)
        state = self._wait_until_finished(manager)

        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["completed"], 5)
        self.assertEqual(state["saved"], 5)
        self.assertEqual(state["errors"], 0)
        self.assertEqual(state["workers"], 2)
        self.assertTrue(state["run_id"])
        self.assertTrue(state["started_at"])
        self.assertTrue(state["finished_at"])
        self.assertGreater(state["requests_per_second"], 0)
        self.assertTrue(state["references"]["recipe"].startswith("SIM-"))
        self.assertEqual(state["recent"][0]["measured_angle"], 24.5)
        self.assertEqual(
            state["recent"][0]["recipe"],
            state["references"]["recipe"],
        )
        self.assertIsNotNone(state["recent"][0]["inspection_id"])
        with self.app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM inspections WHERE shift_name='SIMULACION'"
            )
            self.assertEqual(cursor.fetchone()[0], 5)
            cursor.close()

    def test_stop_keeps_in_flight_result_and_prevents_more_requests(self):
        manager = SimulationManager()
        request_started = threading.Event()
        finish_request = threading.Event()

        def delayed_capture(_app, _references, external_id):
            request_started.set()
            finish_request.wait(timeout=5)
            return {"id": 1, "status": "accepted", "external_id": external_id}

        with patch.object(manager, "_create_capture", side_effect=delayed_capture):
            manager.start(self.app, request_count=100, workers=1)
            self.assertTrue(request_started.wait(timeout=5))
            self.assertEqual(manager.stop()["status"], "stopping")
            finish_request.set()
            state = self._wait_until_finished(manager)

        self.assertEqual(state["status"], "stopped")
        self.assertEqual(state["completed"], 1)
        self.assertEqual(state["saved"], 1)


if __name__ == "__main__":
    unittest.main()
