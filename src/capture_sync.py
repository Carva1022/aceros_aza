import json
import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Generator

from flask import Flask

from src.database.connection import get_db, transaction
from src.web.image_storage import remove_inspection_image

logger = logging.getLogger(__name__)
_SYNC_BATCH_SIZE = 50


class CaptureValidationError(ValueError):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def _connect_outbox(path: str | Path) -> sqlite3.Connection:
    outbox_path = Path(path)
    outbox_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(outbox_path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS capture_outbox ("
            "external_id TEXT PRIMARY KEY, payload TEXT NOT NULL, image_path TEXT, "
            "queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT)"
        )
    except Exception:
        connection.close()
        raise
    return connection


@contextmanager
def _outbox_transaction(path: str | Path) -> Generator[sqlite3.Connection, None, None]:
    connection = _connect_outbox(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def enqueue_capture(
    outbox_path: str | Path,
    external_id: str,
    payload: dict[str, Any],
    image_path: str | None,
) -> bool:
    with _outbox_transaction(outbox_path) as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO capture_outbox (external_id, payload, image_path) "
            "VALUES (?, ?, ?)",
            (external_id, json.dumps(payload), image_path),
        )
        return cursor.rowcount == 1


def pending_captures(outbox_path: str | Path) -> list[dict[str, Any]]:
    with _outbox_transaction(outbox_path) as connection:
        rows = connection.execute(
            "SELECT external_id, payload, image_path FROM capture_outbox "
            "ORDER BY queued_at, external_id LIMIT ?",
            (_SYNC_BATCH_SIZE,),
        ).fetchall()
    return [
        {
            "external_id": row["external_id"],
            "payload": json.loads(row["payload"]),
            "image_path": row["image_path"],
        }
        for row in rows
    ]


def forget_capture(outbox_path: str | Path, external_id: str) -> None:
    with _outbox_transaction(outbox_path) as connection:
        connection.execute(
            "DELETE FROM capture_outbox WHERE external_id=?",
            (external_id,),
        )


def record_capture_failure(
    outbox_path: str | Path,
    external_id: str,
    error: str,
) -> None:
    with _outbox_transaction(outbox_path) as connection:
        connection.execute(
            "UPDATE capture_outbox SET attempts=attempts+1, last_error=? "
            "WHERE external_id=?",
            (error[:1000], external_id),
        )


def process_capture(
    payload: dict[str, Any],
    image_path: str | None,
    record_validation_event: bool = True,
) -> dict[str, Any]:
    external_id = str(payload["external_id"]).strip()
    cursor = get_db().cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT id, status, image_path FROM inspections WHERE external_id=%s",
            (external_id,),
        )
        existing = cursor.fetchone()
        if existing:
            if image_path and image_path != existing["image_path"]:
                remove_inspection_image(image_path)
            return {
                "id": existing["id"],
                "status": existing["status"],
                "duplicate": True,
            }

        cursor.execute(
            "SELECT id, min_angle, max_angle FROM recipes WHERE name=%s AND active=TRUE",
            (str(payload["recipe"]),),
        )
        recipe = cursor.fetchone()
        cursor.execute("SELECT id FROM lots WHERE code=%s", (str(payload["lot"]),))
        lot = cursor.fetchone()
        cursor.execute(
            "SELECT id, lot_id FROM batches WHERE code=%s",
            (str(payload["batch"]),),
        )
        batch = cursor.fetchone()
        operator_username = str(payload.get("operator", "")).strip()
        operator = None
        if operator_username:
            cursor.execute(
                "SELECT id FROM users WHERE username=%s AND active=TRUE",
                (operator_username,),
            )
            operator = cursor.fetchone()
    finally:
        cursor.close()

    if operator_username and not operator:
        raise CaptureValidationError(
            "El operador indicado no existe o está desactivado",
            422,
        )
    if not lot or not batch or batch["lot_id"] != lot["id"]:
        if record_validation_event:
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO events (event_type, message) VALUES (%s, %s)",
                    ("capture_validation", f"Referencias no válidas para inspección {external_id}"),
                )
                cursor.close()
        raise CaptureValidationError(
            "Lote o batch inexistente, o batch asociado a otro lote",
            422,
        )

    angle = float(payload["measured_angle"])
    inspected_at = payload["inspected_at"]
    status = (
        "review"
        if not recipe
        else (
            "accepted"
            if float(recipe["min_angle"]) <= angle <= float(recipe["max_angle"])
            else "rejected"
        )
    )

    try:
        with transaction() as connection:
            cursor = connection.cursor()
            cursor.execute(
                "INSERT INTO inspections "
                "(external_id, inspected_at, shift_name, recipe_id, lot_id, batch_id, operator_id, "
                "measured_angle, status, image_path) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    external_id,
                    inspected_at,
                    str(payload.get("shift", ""))[:40],
                    recipe["id"] if recipe else None,
                    lot["id"],
                    batch["id"],
                    operator["id"] if operator else None,
                    angle,
                    status,
                    image_path,
                ),
            )
            inspection_id = cursor.lastrowid
            if status == "rejected":
                cursor.execute(
                    "INSERT INTO events (inspection_id, event_type, message) "
                    "VALUES (%s,%s,%s)",
                    (
                        inspection_id,
                        "inspection_rejected",
                        "La medición está fuera de la tolerancia de la receta.",
                    ),
                )
            elif status == "review":
                cursor.execute(
                    "INSERT INTO events (inspection_id, event_type, message) "
                    "VALUES (%s,%s,%s)",
                    (
                        inspection_id,
                        "recipe_unavailable",
                        "Receta inexistente o inactiva; requiere revisión.",
                    ),
                )
            cursor.close()
    except sqlite3.IntegrityError:
        cursor = get_db().cursor(dictionary=True)
        try:
            cursor.execute(
                "SELECT id, status, image_path FROM inspections WHERE external_id=%s",
                (external_id,),
            )
            existing = cursor.fetchone()
        finally:
            cursor.close()
        if existing:
            if image_path and image_path != existing["image_path"]:
                remove_inspection_image(image_path)
            return {
                "id": existing["id"],
                "status": existing["status"],
                "duplicate": True,
            }
        raise

    return {"id": inspection_id, "status": status, "duplicate": False}


def sync_pending_captures(app: Flask) -> None:
    with app.app_context():
        outbox_path = app.config["CAPTURE_OUTBOX_PATH"]
        for capture in pending_captures(outbox_path):
            external_id = capture["external_id"]
            try:
                process_capture(
                    capture["payload"],
                    capture["image_path"],
                    record_validation_event=False,
                )
                forget_capture(outbox_path, external_id)
                logger.info("Inspección pendiente %s sincronizada con SQLite.", external_id)
            except Exception as error:
                record_capture_failure(outbox_path, external_id, str(error))
                logger.exception(
                    "No fue posible sincronizar la inspección pendiente %s; "
                    "se conservará para reintentar.",
                    external_id,
                )
