import unittest
from unittest.mock import patch

from src.capture_sync import process_capture


class _ReadCursor:
    def __init__(self):
        self.result = None

    def execute(self, statement, params=None):
        if "FROM inspections" in statement:
            self.result = None
        elif "FROM recipes" in statement:
            self.result = {"id": 2, "min_angle": 20, "max_angle": 30}
        elif "FROM lots" in statement:
            self.result = {"id": 4}
        elif "FROM batches" in statement:
            self.result = {"id": 5, "lot_id": 4}
        elif "FROM users" in statement:
            self.result = {"id": 11}

    def fetchone(self):
        return self.result

    def close(self):
        pass


class _WriteCursor:
    def __init__(self):
        self.lastrowid = 15
        self.insert = None

    def execute(self, statement, params=None):
        if "INSERT INTO inspections" in statement:
            self.insert = (statement, params)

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


class CaptureOperatorTests(unittest.TestCase):
    def test_capture_associates_active_operator_account(self):
        reader = _Connection(_ReadCursor())
        writer_cursor = _WriteCursor()
        writer = _Connection(writer_cursor)
        payload = {
            "external_id": "capture-operator-01",
            "inspected_at": "2026-11-15 10:00:00",
            "recipe": "Producto A",
            "lot": "LOTE-01",
            "batch": "BATCH-0001",
            "operator": "operador1",
            "measured_angle": 24.5,
        }

        with (
            patch("src.capture_sync.get_db", return_value=reader),
            patch(
                "src.capture_sync.transaction",
                return_value=_Transaction(writer),
            ),
        ):
            result = process_capture(payload, image_path=None)

        self.assertEqual(result["id"], 15)
        self.assertEqual(writer_cursor.insert[1][6], 11)


if __name__ == "__main__":
    unittest.main()
