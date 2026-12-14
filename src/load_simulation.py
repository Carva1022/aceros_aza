"""Send synthetic captures to the local AZA API and remove the test records."""

import argparse
import ipaddress
import json
import math
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import closing
from pathlib import Path
from typing import TextIO

from flask import Flask
from werkzeug.serving import WSGIRequestHandler, make_server

from src.core.config import Config
from src.database.connection import close_db, transaction
from src.database.models import inicializar_db
from src.web.routes import bp

_DEFAULT_URL = "http://127.0.0.1:5000/api/inspections"
_MAX_REQUESTS = 10_000
_MAX_WORKERS = 64
_DELETE_CHUNK_SIZE = 500


class _QuietRequestHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


def _validate_local_url(api_url: str) -> None:
    parsed = urllib.parse.urlsplit(api_url)
    if parsed.scheme not in {"http", "https"} or parsed.path.rstrip("/") != "/api/inspections":
        raise ValueError("La URL debe apuntar a /api/inspections usando HTTP o HTTPS.")
    try:
        parsed.port
    except ValueError as error:
        raise ValueError("La URL del endpoint no es válida.") from error
    host = parsed.hostname or ""
    try:
        is_loopback = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise ValueError("Por seguridad, la simulación solo puede apuntar a una app local.")


def _read_references(database_path: Path) -> tuple[str, str, str]:
    if not database_path.is_file():
        raise RuntimeError(
            f"No existe la base configurada ({database_path}); inicia/configura primero la app."
        )
    try:
        connection = sqlite3.connect(database_path, timeout=30)
        try:
            connection.execute("PRAGMA query_only = ON")
            row = connection.execute(
                "SELECT r.name, l.code, b.code "
                "FROM recipes r "
                "CROSS JOIN lots l "
                "JOIN batches b ON b.lot_id=l.id "
                "WHERE r.active=1 "
                "ORDER BY r.id, l.id, b.id LIMIT 1"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise RuntimeError(f"No se pudieron leer referencias de la app: {error}") from error
    if not row:
        raise RuntimeError(
            "La base no tiene una receta activa junto con un lote y batch asociados. "
            "Crea esas referencias en la app y vuelve a intentar."
        )
    return tuple(str(value) for value in row)


def _external_id(run_id: str, index: int) -> str:
    return f"sim-{run_id}-{index:08d}"


def _send_capture(
    api_url: str,
    api_key: str,
    references: tuple[str, str, str],
    run_id: str,
    index: int,
) -> tuple[int, float, str | None]:
    external_id = _external_id(run_id, index)
    recipe, lot, batch = references
    payload = {
        "external_id": external_id,
        "recipe": recipe,
        "lot": lot,
        "batch": batch,
        "measured_angle": 24.5,
        "shift": "SIMULACION",
    }
    request = urllib.request.Request(
        api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "X-API-Key": api_key,
        },
        method="POST",
    )
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read()
            return response.status, time.perf_counter() - started, None
    except urllib.error.HTTPError as error:
        details = error.read(500).decode("utf-8", errors="replace")
        return error.code, time.perf_counter() - started, details
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return 0, time.perf_counter() - started, str(error)


def _delete_matching_rows(connection: sqlite3.Connection, table: str, ids: list[str]) -> int:
    deleted = 0
    for offset in range(0, len(ids), _DELETE_CHUNK_SIZE):
        chunk = ids[offset : offset + _DELETE_CHUNK_SIZE]
        placeholders = ",".join("?" for _ in chunk)
        cursor = connection.execute(
            f"DELETE FROM {table} WHERE external_id IN ({placeholders})",
            chunk,
        )
        deleted += cursor.rowcount
    return deleted


def _cleanup_records(
    database_path: Path,
    outbox_path: Path,
    external_ids: list[str],
) -> dict[str, int]:
    result = {"inspections": 0, "queued": 0}
    cleanup_errors = []
    if not external_ids:
        return result

    try:
        with closing(sqlite3.connect(database_path, timeout=30)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            result["inspections"] = _delete_matching_rows(
                connection, "inspections", external_ids
            )
    except sqlite3.Error as error:
        cleanup_errors.append(f"inspecciones: {error}")

    if outbox_path.is_file():
        try:
            with closing(sqlite3.connect(outbox_path, timeout=30)) as connection, connection:
                exists = connection.execute(
                    "SELECT 1 FROM sqlite_master "
                    "WHERE type='table' AND name='capture_outbox'"
                ).fetchone()
                if exists:
                    result["queued"] = _delete_matching_rows(
                        connection, "capture_outbox", external_ids
                    )
        except sqlite3.Error as error:
            cleanup_errors.append(f"cola de capturas: {error}")
    if cleanup_errors:
        raise RuntimeError("No se pudo completar la limpieza (" + "; ".join(cleanup_errors) + ").")
    return result


def run_simulation(
    request_count: int,
    workers: int,
    output: TextIO,
    api_url: str = _DEFAULT_URL,
    api_key: str | None = None,
    database_path: Path | None = None,
    outbox_path: Path | None = None,
    references: tuple[str, str, str] | None = None,
) -> dict:
    if not 1 <= request_count <= _MAX_REQUESTS:
        raise ValueError(f"--requests debe estar entre 1 y {_MAX_REQUESTS}.")
    if not 1 <= workers <= _MAX_WORKERS:
        raise ValueError(f"--workers debe estar entre 1 y {_MAX_WORKERS}.")
    _validate_local_url(api_url)

    key = Config.CAPTURE_API_KEY if api_key is None else api_key
    if not key:
        raise RuntimeError(
            "La API de captura está deshabilitada. Configura AZA_CAPTURE_API_KEY en .env."
        )
    configured_database = Path(database_path or Config.DATABASE_PATH)
    configured_outbox = Path(outbox_path or Config.CAPTURE_OUTBOX_PATH)
    selected_references = references or _read_references(configured_database)

    latencies = []
    status_counts = {}
    errors = 0
    first_error = None
    completed = 0
    run_id = uuid.uuid4().hex[:12]
    all_external_ids = [
        _external_id(run_id, index) for index in range(request_count)
    ]
    started = time.perf_counter()
    output.write(
        f"Enviando {request_count} capturas sintéticas a {api_url} "
        f"con {workers} trabajadores; se limpiarán al terminar.\n"
        f"  Receta/lote/batch: {selected_references[0]} / "
        f"{selected_references[1]} / {selected_references[2]}\n"
    )
    output.flush()

    try:
        next_index = 0
        pending = {}
        with ThreadPoolExecutor(max_workers=workers) as executor:
            while next_index < min(request_count, workers):
                pending[
                    executor.submit(
                        _send_capture,
                        api_url,
                        key,
                        selected_references,
                        run_id,
                        next_index,
                    )
                ] = next_index
                next_index += 1

            last_report = time.perf_counter()
            while pending:
                finished, _ = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
                for future in finished:
                    pending.pop(future)
                    try:
                        status, latency, error = future.result()
                    except Exception as exception:
                        status, latency, error = 0, 0.0, str(exception)
                    completed += 1
                    status_counts[status] = status_counts.get(status, 0) + 1
                    latencies.append(latency)
                    if status != 201 or error:
                        errors += 1
                        if first_error is None:
                            first_error = error or f"HTTP {status}"
                    if next_index < request_count:
                        pending[
                            executor.submit(
                                _send_capture,
                                api_url,
                                key,
                                selected_references,
                                run_id,
                                next_index,
                            )
                        ] = next_index
                        next_index += 1

                now = time.perf_counter()
                if finished and (now - last_report >= 1 or completed == request_count):
                    elapsed = now - started
                    rate = completed / elapsed if elapsed else 0
                    output.write(
                        f"\rRecibidas: {completed}/{request_count} | "
                        f"Errores: {errors} | Velocidad: {rate:.1f} req/s"
                    )
                    output.flush()
    finally:
        cleanup = _cleanup_records(
            configured_database,
            configured_outbox,
            all_external_ids,
        )

    elapsed = time.perf_counter() - started
    ordered_latencies = sorted(latencies)
    p95_index = max(0, math.ceil(len(ordered_latencies) * 0.95) - 1)
    cleanup_expected = status_counts.get(201, 0) + status_counts.get(202, 0)
    cleanup_complete = (
        cleanup["inspections"] + cleanup["queued"] >= cleanup_expected
    )
    summary = {
        "requests": request_count,
        "completed": completed,
        "errors": errors,
        "status_counts": status_counts,
        "elapsed_seconds": elapsed,
        "requests_per_second": completed / elapsed if elapsed else 0,
        "average_latency_ms": (
            sum(ordered_latencies) / len(ordered_latencies) * 1000
            if ordered_latencies
            else 0
        ),
        "p95_latency_ms": ordered_latencies[p95_index] * 1000 if ordered_latencies else 0,
        "first_error": first_error,
        "cleanup": cleanup,
        "cleanup_complete": cleanup_complete,
    }
    output.write("\n\nResultado de la simulación:\n")
    output.write(f"  Respuestas HTTP: {status_counts}\n")
    output.write(f"  Errores: {errors}/{request_count}\n")
    output.write(f"  Duración: {elapsed:.2f} s\n")
    output.write(f"  Velocidad: {summary['requests_per_second']:.1f} req/s\n")
    output.write(f"  Latencia promedio: {summary['average_latency_ms']:.1f} ms\n")
    output.write(f"  Latencia p95: {summary['p95_latency_ms']:.1f} ms\n")
    output.write(
        f"  Limpieza: {cleanup['inspections']} inspecciones y "
        f"{cleanup['queued']} capturas pendientes eliminadas.\n"
    )
    if not cleanup_complete:
        output.write(
            "  AVISO: no se confirmó la eliminación de todos los registros de prueba; "
            "verifica la ruta de base de datos configurada.\n"
        )
    output.write(
        "  Estado: "
        + (
            "sin fallos detectados y datos de prueba eliminados"
            if errors == 0
            and status_counts.get(201) == request_count
            and cleanup_complete
            else f"revisar respuestas y registros; primer error: {first_error or 'respuesta inesperada'}"
        )
        + "\n"
    )
    output.flush()
    return summary


def run_isolated_simulation(
    request_count: int,
    workers: int,
    output: TextIO,
) -> dict:
    with tempfile.TemporaryDirectory(prefix="aza-load-sim-") as directory:
        root = Path(directory)
        database_path = root / "simulation.sqlite3"
        outbox_path = root / "capture-outbox.sqlite3"
        app = Flask(__name__)
        app.config.update(
            TESTING=True,
            SECRET_KEY=secrets.token_urlsafe(32),
            DATABASE_PATH=database_path,
            CAPTURE_API_KEY=secrets.token_urlsafe(32),
            CAPTURE_OUTBOX_PATH=outbox_path,
            IMAGE_DIR=root / "images",
            MAX_CONTENT_LENGTH=12 * 1024 * 1024,
            MAX_IMAGE_SIZE=10 * 1024 * 1024,
        )
        app.register_blueprint(bp)
        app.teardown_appcontext(close_db)
        with app.app_context():
            inicializar_db()
            with transaction() as connection:
                cursor = connection.cursor()
                cursor.execute(
                    "INSERT INTO recipes (name, min_angle, max_angle) "
                    "VALUES (%s, %s, %s)",
                    ("RECETA-SIMULACION", 20, 30),
                )
                cursor.execute(
                    "INSERT INTO lots (code) VALUES (%s)",
                    ("LOTE-SIMULACION",),
                )
                lot_id = cursor.lastrowid
                cursor.execute(
                    "INSERT INTO batches (code, lot_id) VALUES (%s, %s)",
                    ("BATCH-SIMULACION", lot_id),
                )
                cursor.close()

        server = make_server(
            "127.0.0.1",
            0,
            app,
            threaded=True,
            request_handler=_QuietRequestHandler,
        )
        server_thread = threading.Thread(
            target=server.serve_forever,
            daemon=True,
        )
        server_thread.start()
        try:
            output.write(
                "Modo aislado: API local y base SQLite temporal; "
                "no se usará la base de datos configurada en .env.\n"
            )
            output.flush()
            return run_simulation(
                request_count,
                workers,
                output=output,
                api_url=(
                    f"http://127.0.0.1:{server.server_port}/api/inspections"
                ),
                api_key=app.config["CAPTURE_API_KEY"],
                database_path=database_path,
                outbox_path=outbox_path,
                references=(
                    "RECETA-SIMULACION",
                    "LOTE-SIMULACION",
                    "BATCH-SIMULACION",
                ),
            )
        finally:
            server.shutdown()
            server_thread.join()
            server.server_close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Prueba la API AZA en una base temporal aislada o contra una app local."
        )
    )
    parser.add_argument(
        "--url",
        help=(
            "URL del endpoint local; al indicarla, usa una app ya iniciada "
            f"(predeterminado: {_DEFAULT_URL})."
        ),
    )
    parser.add_argument(
        "--against-app",
        action="store_true",
        help="Probar la app ya iniciada en la URL predeterminada o en --url.",
    )
    parser.add_argument(
        "--requests",
        type=int,
        default=20,
        help=f"Número de capturas sintéticas (1-{_MAX_REQUESTS}; predeterminado: 20).",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=4,
        help=f"Solicitudes concurrentes (1-{_MAX_WORKERS}; predeterminado: 4).",
    )
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    try:
        if args.against_app or args.url:
            summary = run_simulation(
                args.requests,
                args.workers,
                output=sys.stdout,
                api_url=args.url or _DEFAULT_URL,
            )
        else:
            summary = run_isolated_simulation(
                args.requests,
                args.workers,
                output=sys.stdout,
            )
    except (ValueError, RuntimeError) as error:
        raise SystemExit(str(error)) from error
    return 0 if summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
