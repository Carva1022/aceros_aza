import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Iterator

from flask import current_app, g


_GROUP_CONCAT_ORDER = re.compile(r"GROUP_CONCAT\(([^()]+?)\s+ORDER BY\s+[^()]+?\)")


def _regexp(pattern: str, value: str | None) -> int:
    return int(value is not None and re.search(pattern, value) is not None)


def _timestamp_diff(unit: str, start: str | None, end: str | None) -> int | None:
    if start is None or end is None:
        return None
    try:
        first = datetime.fromisoformat(start)
        second = datetime.fromisoformat(end)
    except ValueError:
        return None
    seconds = (second - first).total_seconds()
    return int(seconds if unit.upper() == "SECOND" else seconds / 60)


def _greatest(first, second):
    if first is None or second is None:
        return None
    return max(first, second)


class SQLiteCursor:
    def __init__(self, cursor: sqlite3.Cursor, dictionary: bool = False):
        self._cursor = cursor
        self._dictionary = dictionary

    def execute(self, statement: str, parameters=()):
        statement = _sqlite_statement(statement)
        return self._cursor.execute(statement, _normalize_parameters(parameters))

    def executemany(self, statement: str, parameters):
        return self._cursor.executemany(
            _sqlite_statement(statement),
            (_normalize_parameters(row) for row in parameters),
        )

    def fetchone(self):
        row = self._cursor.fetchone()
        return dict(row) if row is not None and self._dictionary else row

    def fetchall(self):
        rows = self._cursor.fetchall()
        return [dict(row) for row in rows] if self._dictionary else rows

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def _sqlite_statement(statement: str) -> str:
    statement = statement.replace("%s", "?")
    statement = re.sub(r"\s+FOR UPDATE\b", "", statement, flags=re.IGNORECASE)
    statement = re.sub(r"\bSUBSTRING\s*\(", "SUBSTR(", statement, flags=re.IGNORECASE)
    return _GROUP_CONCAT_ORDER.sub(r"GROUP_CONCAT(\1)", statement)


class SQLiteConnection(sqlite3.Connection):
    def cursor(self, dictionary=False):
        return SQLiteCursor(super().cursor(), dictionary=dictionary)


def _normalize_parameters(parameters):
    if parameters is None:
        return ()
    if not isinstance(parameters, (tuple, list)):
        parameters = (parameters,)
    return tuple(
        value.isoformat(sep=" ") if isinstance(value, datetime)
        else value.isoformat() if isinstance(value, date)
        else int(value) if isinstance(value, bool)
        else value
        for value in parameters
    )


def get_db() -> SQLiteConnection:
    if "db" not in g:
        database_path = Path(current_app.config["DATABASE_PATH"])
        database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            database_path,
            timeout=30,
            isolation_level=None,
            check_same_thread=False,
            factory=SQLiteConnection,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.create_function("REGEXP", 2, _regexp)
        connection.create_function("TIMESTAMPDIFF", 3, _timestamp_diff)
        connection.create_function("GREATEST", 2, _greatest)
        g.db = connection
    return g.db


def close_db(_error: BaseException | None = None) -> None:
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


@contextmanager
def transaction() -> Iterator[SQLiteConnection]:
    connection = get_db()
    connection.execute("BEGIN IMMEDIATE")
    try:
        from flask import has_request_context, request
        before = connection.total_changes
        yield connection
        if (has_request_context() and request.method == "POST" and g.get("user")
                and connection.total_changes > before and not request.path.startswith("/api/")):
            actor = g.user["id"]
            connection.execute("INSERT INTO events(event_type,message) VALUES(?,?)",
                               ("audit", f"Usuario #{actor} · {request.endpoint} · {request.view_args}"))
        connection.commit()
    except Exception:
        connection.rollback()
        raise
