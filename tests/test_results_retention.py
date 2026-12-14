import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flask import Flask

from src.results_retention import _cleanup_lock, _scheduled_cleanup, cleanup_expired_images


class _CleanupCursor:
    def __init__(self):
        self.result = None
        self.closed = False
        self.executed = []
        self.image_rows = [(11, "2020/01/expired.png"), (12, "2020/01/missing.png")]

    def execute(self, query, params=None):
        self.executed.append((query, params))
        if "app_settings" in query:
            self.result = ("1",)
        elif "FROM inspections" in query:
            last_id = params[0]
            self.result = [row for row in self.image_rows if row[0] > last_id]
            self.image_rows = []

    def fetchone(self):
        return self.result

    def fetchall(self):
        return self.result

    def close(self):
        self.closed = True


class _WriteCursor:
    def __init__(self):
        self.rowcount = 1
        self.executed = []
        self.closed = False

    def execute(self, query, params=None):
        self.executed.append((query, params))

    def close(self):
        self.closed = True


class _Connection:
    def __init__(self):
        self.read_cursor = _CleanupCursor()
        self.read_cursor_created = False
        self.write_cursors = []
        self.commits = 0

    def cursor(self):
        if not self.read_cursor_created:
            self.read_cursor_created = True
            return self.read_cursor
        if len(self.write_cursors) < 2:
            cursor = _WriteCursor()
            self.write_cursors.append(cursor)
            return cursor
        return self.read_cursor

    def commit(self):
        self.commits += 1


class RetentionCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.app = Flask(__name__)
        self.app.config["IMAGE_DIR"] = "."
        self.app.config["DATABASE_PATH"] = (
            Path(self.temporary_directory.name) / "aza.sqlite3"
        )
        self.connection = _Connection()

    def test_cleanup_logs_and_unlinks_only_expired_images(self):
        with (
            patch("src.results_retention.get_db", return_value=self.connection),
            patch("src.results_retention.remove_inspection_image", side_effect=[True, False]) as remove,
            patch("src.results_retention.transaction") as transaction,
        ):
            transaction.side_effect = lambda: _TransactionContext(self.connection)
            result = cleanup_expired_images(self.app, deleted_by=7)

        self.assertEqual(result, {
            "status": "completed",
            "scanned": 2,
            "removed": 1,
            "missing": 1,
            "failed": 0,
            "retention_days": 1,
        })
        self.assertEqual(remove.call_args_list[0].args, ("2020/01/expired.png",))
        self.assertEqual(len(transaction.call_args_list), 2)
        write_sql = [sql for cursor in self.connection.write_cursors for sql, _ in cursor.executed]
        self.assertEqual(sum("INSERT INTO deletion_log" in sql for sql in write_sql), 2)
        self.assertEqual(sum("UPDATE inspections SET image_path=NULL" in sql for sql in write_sql), 2)

    def test_existing_lock_skips_cleanup(self):
        with (
            patch("src.results_retention.get_db", return_value=self.connection),
            patch("src.results_retention.remove_inspection_image") as remove,
        ):
            self.assertTrue(_cleanup_lock.acquire(blocking=False))
            try:
                result = cleanup_expired_images(self.app)
            finally:
                _cleanup_lock.release()

        self.assertEqual(result["status"], "already_running")
        remove.assert_not_called()
        self.assertFalse(self.connection.read_cursor.executed)

    def test_scheduled_cleanup_respects_disabled_automatic_retention(self):
        class SettingsCursor:
            def execute(self, _query):
                pass

            def fetchone(self):
                return ("0",)

            def close(self):
                pass

        class SettingsConnection:
            def cursor(self):
                return SettingsCursor()

        with (
            patch("src.results_retention.get_db", return_value=SettingsConnection()),
            patch("src.results_retention.cleanup_expired_images") as cleanup,
        ):
            _scheduled_cleanup(self.app)

        cleanup.assert_not_called()


class _TransactionContext:
    def __init__(self, connection):
        self.connection = connection

    def __enter__(self):
        return self.connection

    def __exit__(self, exc_type, exc_value, traceback):
        if exc_type:
            raise exc_value
        return False


if __name__ == "__main__":
    unittest.main()
