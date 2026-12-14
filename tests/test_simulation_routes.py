import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flask import Flask

from src.database.connection import close_db, transaction
from src.database.models import inicializar_db
from src.simulation_manager import SimulationManager
from src.web import routes


class SimulationRoutesTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        root = Path(self.temporary_directory.name)
        self.app = Flask(
            __name__,
            template_folder=str(Path(__file__).resolve().parents[1] / "src" / "templates"),
            static_folder=str(Path(__file__).resolve().parents[1] / "src" / "static"),
        )
        self.app.config.update(
            TESTING=True,
            SECRET_KEY="simulation-route-test",
            DATABASE_PATH=root / "simulation.sqlite3",
            CAPTURE_OUTBOX_PATH=root / "capture-outbox.sqlite3",
            IMAGE_DIR=root / "images",
            MAX_CONTENT_LENGTH=12 * 1024 * 1024,
            MAX_IMAGE_SIZE=10 * 1024 * 1024,
        )
        self.app.register_blueprint(routes.bp)
        self.app.teardown_appcontext(close_db)
        with self.app.app_context():
            inicializar_db()
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
                    ("simulator", "test-hash"),
                )
                cursor.close()

    def test_simulation_page_starts_and_shows_live_results(self):
        manager = SimulationManager()
        client = self.app.test_client()
        with (
            patch("src.web.routes._permissions_for", return_value={"recipes.manage", "lots.manage"}),
            patch("src.web.routes.simulation_manager", manager),
        ):
            with client.session_transaction() as session:
                session["user_id"] = 1
                session["_csrf_token"] = "test-csrf"

            page = client.get("/simulation")
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"Simulaci\xc3\xb3n en vivo", page.data)

            started = client.post(
                "/simulation/start",
                data={
                    "_csrf_token": "test-csrf",
                    "requests": "4",
                    "workers": "2",
                },
            )
            self.assertEqual(started.status_code, 202)

            deadline = time.monotonic() + 10
            state = started.get_json()
            while state["status"] in {"running", "stopping"}:
                if time.monotonic() >= deadline:
                    self.fail("La simulación no terminó a tiempo.")
                time.sleep(0.02)
                state = client.get("/simulation/status").get_json()

        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["saved"], 4)
        self.assertEqual(len(state["recent"]), 4)


if __name__ == "__main__":
    unittest.main()
