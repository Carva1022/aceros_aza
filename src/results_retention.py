import errno
import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from typing import TypedDict

from apscheduler.schedulers.background import BackgroundScheduler
from flask import Flask, current_app

from src.capture_sync import sync_pending_captures
from src.database.connection import get_db, transaction
from src.web.image_storage import remove_inspection_image

logger = logging.getLogger(__name__)
_BATCH_SIZE = 250
_scheduler: BackgroundScheduler | None = None
_cleanup_lock = Lock()


@contextmanager
def _cleanup_guard(database_path: str | Path):
    if not _cleanup_lock.acquire(blocking=False):
        yield False
        return

    lock_file = None
    lock_acquired = False
    try:
        lock_path = Path(database_path).with_name(
            Path(database_path).name + ".cleanup.lock"
        )
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        lock_file = lock_path.open("a+b")
        if os.name == "nt":
            import msvcrt

            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            try:
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                lock_acquired = True
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EDEADLK, errno.EAGAIN}:
                    raise
        else:
            import fcntl

            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                lock_acquired = True
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EDEADLK, errno.EAGAIN}:
                    raise

        yield lock_acquired
    finally:
        if lock_file is not None:
            if lock_acquired:
                if os.name == "nt":
                    import msvcrt

                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            lock_file.close()
        _cleanup_lock.release()


class CleanupResult(TypedDict):
    status: str
    scanned: int
    removed: int
    missing: int
    failed: int
    retention_days: int | None


def cleanup_expired_images(app: Flask, deleted_by: int | None = None) -> CleanupResult:
    """Delete expired image files and keep their inspection records and audit entries."""
    result: CleanupResult = {
        "status": "completed",
        "scanned": 0,
        "removed": 0,
        "missing": 0,
        "failed": 0,
        "retention_days": None,
    }

    with app.app_context():
        connection = get_db()
        cursor = connection.cursor()
        with _cleanup_guard(current_app.config["DATABASE_PATH"]) as lock_acquired:
            if not lock_acquired:
                cursor.close()
                result["status"] = "already_running"
                return result
            try:
                cursor.execute(
                    "SELECT setting_value FROM app_settings "
                    "WHERE setting_key='image_retention_days'"
                )
                setting = cursor.fetchone()
                if not setting:
                    raise RuntimeError("No está configurado el periodo de retención de imágenes.")
                retention_days = int(setting[0])
                if not 1 <= retention_days <= 36500:
                    raise RuntimeError("El periodo de retención almacenado no es válido.")
                result["retention_days"] = retention_days
                cutoff = datetime.now() - timedelta(days=retention_days)
                last_id = 0

                while True:
                    cursor.execute(
                        "SELECT id, image_path FROM inspections "
                        "WHERE id > %s AND inspected_at < %s AND image_path IS NOT NULL "
                        "ORDER BY id LIMIT %s",
                        (last_id, cutoff, _BATCH_SIZE),
                    )
                    rows = cursor.fetchall()
                    if not rows:
                        break
                    last_id = rows[-1][0]

                    for inspection_id, image_path in rows:
                        result["scanned"] += 1
                        try:
                            file_removed = remove_inspection_image(image_path)
                            with transaction() as transaction_connection:
                                transaction_cursor = transaction_connection.cursor()
                                transaction_cursor.execute(
                                    "INSERT INTO deletion_log "
                                    "(inspection_id, image_path, deleted_by) VALUES (%s, %s, %s)",
                                    (inspection_id, image_path, deleted_by),
                                )
                                transaction_cursor.execute(
                                    "UPDATE inspections SET image_path=NULL "
                                    "WHERE id=%s AND image_path=%s",
                                    (inspection_id, image_path),
                                )
                                if transaction_cursor.rowcount != 1:
                                    raise RuntimeError(
                                        f"No se pudo actualizar la imagen de la inspección {inspection_id}."
                                    )
                                transaction_cursor.close()
                            result["removed" if file_removed else "missing"] += 1
                        except (OSError, ValueError, sqlite3.Error, RuntimeError):
                            result["failed"] += 1
                            logger.exception(
                                "No fue posible limpiar la imagen de inspección %s.",
                                inspection_id,
                            )

                logger.info(
                    "Limpieza de imágenes terminada: vencidas=%s, retiradas=%s, "
                    "faltantes=%s, fallidas=%s.",
                    result["scanned"],
                    result["removed"],
                    result["missing"],
                    result["failed"],
                )
                return result
            finally:
                cursor.close()


def retire_inspection_image(
    app: Flask,
    inspection_id: int,
    deleted_by: int | None,
) -> str:
    """Remove one inspection image immediately and record it in the retention audit."""
    with app.app_context():
        with _cleanup_guard(current_app.config["DATABASE_PATH"]) as lock_acquired:
            if not lock_acquired:
                return "already_running"
            cursor = get_db().cursor()
            try:
                cursor.execute(
                    "SELECT image_path FROM inspections WHERE id=%s",
                    (inspection_id,),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
            if row is None:
                return "not_found"
            image_path = row[0]
            if not image_path:
                return "no_image"

            file_removed = remove_inspection_image(image_path)
            with transaction() as connection:
                cursor = connection.cursor()
                try:
                    cursor.execute(
                        "INSERT INTO deletion_log "
                        "(inspection_id, image_path, deleted_by) VALUES (%s, %s, %s)",
                        (inspection_id, image_path, deleted_by),
                    )
                    cursor.execute(
                        "UPDATE inspections SET image_path=NULL "
                        "WHERE id=%s AND image_path=%s",
                        (inspection_id, image_path),
                    )
                    if cursor.rowcount != 1:
                        raise RuntimeError(
                            f"No se pudo actualizar la imagen de la inspección {inspection_id}."
                        )
                finally:
                    cursor.close()
            return "removed" if file_removed else "missing"


def _scheduled_cleanup(app: Flask) -> None:
    try:
        with app.app_context():
            cursor = get_db().cursor()
            cursor.execute(
                "SELECT setting_value FROM app_settings "
                "WHERE setting_key='image_retention_enabled'"
            )
            setting = cursor.fetchone()
            cursor.close()
            if setting and setting[0] != "1":
                logger.info("Se omitió la limpieza automática de imágenes por configuración.")
                return
        result = cleanup_expired_images(app)
        if result["status"] == "already_running":
            logger.info("Se omitió la limpieza programada porque ya hay otra ejecución activa.")
    except Exception:
        logger.exception("Falló la limpieza programada de imágenes.")


def _scheduled_capture_sync(app: Flask) -> None:
    try:
        sync_pending_captures(app)
    except Exception:
        logger.exception("Falló la sincronización de capturas pendientes.")


def start_retention_scheduler(app: Flask) -> None:
    """Start one daily cleanup scheduler per process."""
    global _scheduler
    if app.config.get("TESTING") or (_scheduler is not None and _scheduler.running):
        return

    scheduler = BackgroundScheduler(timezone=app.config.get("TIMEZONE", "UTC"))
    scheduler.add_job(
        _scheduled_cleanup,
        trigger="interval",
        hours=24,
        args=(app,),
        id="aza_image_retention_cleanup",
        next_run_time=datetime.now().astimezone() + timedelta(minutes=1),
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        _scheduled_capture_sync,
        trigger="interval",
        minutes=1,
        args=(app,),
        id="aza_pending_capture_sync",
        next_run_time=datetime.now().astimezone() + timedelta(seconds=20),
        max_instances=1,
        coalesce=True,
    )
    import os
    if os.getenv("AZA_BACKUP_DIR"):
        from src.respaldo import backup
        scheduler.add_job(backup, trigger="interval", hours=1, args=(app.config, os.environ["AZA_BACKUP_DIR"]),
                          id="aza_backup", max_instances=1, coalesce=True)
    scheduler.start()
    _scheduler = scheduler
    app.extensions["aza_retention_scheduler"] = scheduler
    logger.info(
        "Limpieza automática de imágenes y sincronización de capturas pendientes activas."
    )
