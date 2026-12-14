import unittest
from unittest.mock import patch

from flask import Flask, g, session

from src.web import routes


class _BatchCursor:
    def __init__(self, sequence, existing_max):
        self.sequence = sequence
        self.existing_max = existing_max
        self.result = None
        self.inserted = None

    def execute(self, statement, params=None):
        if "batch_code_sequence" in statement and "SELECT" in statement:
            self.result = (str(self.sequence),)
        elif "SELECT COALESCE(MAX" in statement:
            self.result = (self.existing_max,)
        elif "UPDATE app_settings" in statement:
            self.sequence = int(params[0])
        elif "INSERT INTO batches" in statement:
            self.inserted = params

    def fetchone(self):
        return self.result

    def close(self):
        pass


class _Connection:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self, dictionary=False):
        del dictionary
        return self._cursor


class _Transaction:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, _exc_type, _exc_value, _traceback):
        return False


class BatchGenerationAndExportTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.secret_key = "test-secret"
        self.app.register_blueprint(routes.bp)

    def test_batch_code_uses_number_after_existing_manual_batches(self):
        cursor = _BatchCursor(sequence=0, existing_max=18)
        connection = _Connection(cursor)
        with self.app.test_request_context(
            "/admin/batches",
            method="POST",
            data={"lot_id": "7"},
        ):
            session["user_id"] = 1
            g.user = {"id": 1}
            g.permissions = {"lots.manage"}
            with patch.object(
                routes,
                "transaction",
                return_value=_Transaction(connection),
            ):
                response = routes.create_batch()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(cursor.inserted, ("BATCH-0019", "7"))
        self.assertEqual(cursor.sequence, 19)

    def test_export_reuses_filters_and_neutralizes_spreadsheet_formulas(self):
        class ExportCursor:
            def __init__(self):
                self.statement = ""
                self.params = None

            def execute(self, statement, params=None):
                self.statement = statement
                self.params = params

            def fetchall(self):
                return [{
                    "id": 3,
                    "inspected_at": "2026-11-15 10:00:00",
                    "shift_name": "Mañana",
                    "status": "accepted",
                    "measured_angle": 24.5,
                    "recipe": "=HYPERLINK(\"https://example.invalid\")",
                    "wire_rod_material": "acero al carbono",
                    "wire_rod_grade": "SAE 1008",
                    "lot": "LOT-1",
                    "batch": "BATCH-0019",
                    "operator": "ana",
                }]

            def close(self):
                pass

        cursor = ExportCursor()
        connection = _Connection(cursor)
        with self.app.test_request_context(
            "/inspections/export.csv?from=2026-11-01&batch=BATCH-0019"
        ):
            session["user_id"] = 1
            g.permissions = {"inspections.read"}
            with patch.object(routes, "get_db", return_value=connection):
                response = routes.export_inspections()

        self.assertIn("b.code LIKE %s", cursor.statement)
        self.assertEqual(cursor.params, ("2026-11-01", "%BATCH-0019%"))
        self.assertTrue(response.headers["Content-Disposition"].startswith("attachment;"))
        self.assertIn("'=HYPERLINK", response.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
