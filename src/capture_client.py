import argparse
from contextlib import contextmanager
import json
import logging
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Generator
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    Request,
    build_opener,
)

_MAX_IMAGE_BYTES = 10 * 1024 * 1024
_BATCH_SIZE = 50
_REQUIRED_FIELDS = ("external_id", "recipe", "lot", "batch", "measured_angle")
_logger = logging.getLogger("aza.capture_client")


class CaptureClientError(Exception):
    """Raised when a capture cannot be queued or acknowledged by the server."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        del args, kwargs
        return None


class CaptureOutbox:
    """Persistent local queue for captures awaiting server acknowledgement."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS capture_outbox ("
                "external_id TEXT PRIMARY KEY, payload TEXT NOT NULL, "
                "image_name TEXT, image_data BLOB, queued_at TEXT NOT NULL "
                "DEFAULT CURRENT_TIMESTAMP, attempts INTEGER NOT NULL DEFAULT 0, "
                "last_error TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    @contextmanager
    def _connection(self) -> Generator[sqlite3.Connection, None, None]:
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def enqueue(
        self,
        metadata: dict[str, Any],
        image_path: str | Path | None = None,
    ) -> None:
        missing = [
            field
            for field in _REQUIRED_FIELDS
            if metadata.get(field) in (None, "")
        ]
        if missing:
            raise CaptureClientError(
                "Faltan campos obligatorios: " + ", ".join(missing)
            )

        external_id = str(metadata["external_id"]).strip()
        if not external_id or len(external_id) > 120:
            raise CaptureClientError(
                "external_id debe tener entre 1 y 120 caracteres."
            )
        payload = dict(metadata)
        payload["external_id"] = external_id
        try:
            payload_json = json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError) as error:
            raise CaptureClientError(
                "Los datos de la captura no se pueden convertir a JSON."
            ) from error

        image_name = None
        image_data = None
        if image_path is not None:
            source = Path(image_path)
            try:
                with source.open("rb") as image_file:
                    image_data = image_file.read(_MAX_IMAGE_BYTES + 1)
            except OSError as error:
                raise CaptureClientError(
                    f"No se pudo leer la imagen: {error}"
                ) from error
            if len(image_data) > _MAX_IMAGE_BYTES:
                raise CaptureClientError(
                    "La imagen supera el límite de 10 MB."
                )
            if not image_data:
                raise CaptureClientError("La imagen está vacía.")
            image_name = source.name.replace('"', "_").replace("\r", "_").replace("\n", "_")

        try:
            with self._connection() as connection:
                connection.execute(
                    "INSERT INTO capture_outbox "
                    "(external_id, payload, image_name, image_data) "
                    "VALUES (?, ?, ?, ?)",
                    (external_id, payload_json, image_name, image_data),
                )
        except sqlite3.IntegrityError as error:
            raise CaptureClientError(
                f"Ya hay una captura en cola con external_id={external_id!r}."
            ) from error
        _logger.info("Captura %s guardada en la cola local.", external_id)

    def pending(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT external_id, payload, image_name, image_data "
                "FROM capture_outbox ORDER BY queued_at, external_id LIMIT ?",
                (_BATCH_SIZE,),
            ).fetchall()
        return [
            {
                "external_id": row["external_id"],
                "payload": json.loads(row["payload"]),
                "image_name": row["image_name"],
                "image_data": row["image_data"],
            }
            for row in rows
        ]

    def count(self) -> int:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS total FROM capture_outbox"
            ).fetchone()
        return int(row["total"])

    def acknowledge(self, external_id: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "DELETE FROM capture_outbox WHERE external_id=?",
                (external_id,),
            )

    def record_failure(self, external_id: str, message: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "UPDATE capture_outbox SET attempts=attempts+1, last_error=? "
                "WHERE external_id=?",
                (message[:1000], external_id),
            )


class _RemoteAPIError(CaptureClientError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


def _validate_endpoint(api_url: str, api_key: str) -> None:
    parsed = urlsplit(api_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise CaptureClientError(
            "AZA_CAPTURE_API_URL debe ser una URL HTTP(S) completa."
        )
    if parsed.username or parsed.password or parsed.fragment:
        raise CaptureClientError(
            "La URL de la API no debe incluir credenciales ni fragmentos."
        )
    if not api_key:
        raise CaptureClientError("Falta configurar AZA_CAPTURE_API_KEY.")


def _multipart_body(capture: dict[str, Any]) -> tuple[str, bytes]:
    boundary = f"----AZACapture{uuid.uuid4().hex}"
    boundary_bytes = boundary.encode("ascii")
    chunks = [
        b"--" + boundary_bytes + b"\r\n",
        b'Content-Disposition: form-data; name="metadata"\r\n',
        b"Content-Type: application/json; charset=utf-8\r\n\r\n",
        json.dumps(
            capture["payload"],
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8"),
        b"\r\n",
    ]
    if capture["image_data"] is not None:
        filename = capture["image_name"] or "capture"
        chunks.extend(
            [
                b"--" + boundary_bytes + b"\r\n",
                (
                    'Content-Disposition: form-data; name="image"; '
                    f'filename="{filename}"\r\n'
                ).encode("utf-8"),
                b"Content-Type: application/octet-stream\r\n\r\n",
                capture["image_data"],
                b"\r\n",
            ]
        )
    chunks.extend([b"--" + boundary_bytes + b"--\r\n"])
    return boundary, b"".join(chunks)


def _send_capture(
    capture: dict[str, Any],
    api_url: str,
    api_key: str,
    timeout: float,
) -> dict[str, Any]:
    boundary, body = _multipart_body(capture)
    request = Request(
        api_url,
        data=body,
        headers={
            "X-API-Key": api_key, "X-Device-ID": os.getenv("AZA_DEVICE_ID",""),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
        method="POST",
    )
    opener = build_opener(_NoRedirectHandler())
    try:
        response = opener.open(request, timeout=timeout)
    except HTTPError as error:
        try:
            response_body = error.read(2048).decode("utf-8", errors="replace")
        finally:
            error.close()
        raise _RemoteAPIError(
            error.code,
            f"El servidor respondió HTTP {error.code}: {response_body}",
        ) from error
    except (URLError, TimeoutError, OSError) as error:
        raise CaptureClientError(
            f"No se pudo conectar con el servidor: {error}"
        ) from error

    try:
        response_body = response.read(1024 * 1024).decode(
            "utf-8",
            errors="replace",
        )
        status_code = response.status
    finally:
        response.close()

    try:
        result = json.loads(response_body)
    except json.JSONDecodeError as error:
        raise CaptureClientError(
            "El servidor no devolvió una respuesta JSON válida."
        ) from error
    if not isinstance(result, dict):
        raise CaptureClientError("La respuesta del servidor no es un objeto JSON.")

    acknowledged = (
        status_code == 202
        and result.get("sync_pending") is True
        and result.get("status") == "queued"
    ) or (
        status_code in {200, 201}
        and result.get("status") in {"accepted", "rejected", "review"}
        and (result.get("id") is not None or result.get("duplicate") is True)
    )
    if not acknowledged:
        raise CaptureClientError(
            "El servidor no confirmó la captura: "
            + str(result.get("error", response_body[:500]))
        )
    return result


def sync_once(
    outbox: CaptureOutbox,
    api_url: str,
    api_key: str,
    timeout: float = 10,
) -> dict[str, int]:
    _validate_endpoint(api_url, api_key)
    sent = 0
    failed = 0
    for capture in outbox.pending():
        external_id = capture["external_id"]
        try:
            _send_capture(capture, api_url, api_key, timeout)
        except _RemoteAPIError as error:
            outbox.record_failure(external_id, str(error))
            failed += 1
            _logger.error("%s", error)
            if error.status_code in {408, 429} or error.status_code >= 500:
                break
        except CaptureClientError as error:
            outbox.record_failure(external_id, str(error))
            failed += 1
            _logger.warning(
                "La captura %s sigue en cola: %s",
                external_id,
                error,
            )
            break
        else:
            outbox.acknowledge(external_id)
            sent += 1
            _logger.info("Captura %s confirmada por el servidor.", external_id)

    return {"sent": sent, "failed": failed, "pending": outbox.count()}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Cola local de capturas AZA y reenvío al recuperar conexión."
    )
    parser.add_argument(
        "--db",
        default=os.getenv("AZA_CAPTURE_CLIENT_DB", "data/capture_client.sqlite3"),
        help="Ruta local SQLite de la cola (o AZA_CAPTURE_CLIENT_DB).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    enqueue_parser = subparsers.add_parser(
        "enqueue",
        help="Copiar metadatos e imagen a la cola local.",
    )
    enqueue_parser.add_argument("--metadata", required=True, help="Archivo JSON de metadatos.")
    enqueue_parser.add_argument("--image", help="Archivo de imagen opcional.")

    sync_parser = subparsers.add_parser(
        "sync",
        help="Intentar enviar una tanda de capturas pendientes.",
    )
    sync_parser.add_argument(
        "--timeout",
        type=float,
        default=10,
        help="Tiempo máximo de espera por petición, en segundos.",
    )

    watch_parser = subparsers.add_parser(
        "watch",
        help="Reintentar automáticamente mientras este proceso siga activo.",
    )
    watch_parser.add_argument("--interval", type=float, default=30)
    watch_parser.add_argument("--timeout", type=float, default=10)
    return parser


def _load_metadata(path: str) -> dict[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CaptureClientError(f"No se pudo leer el JSON de metadatos: {error}") from error
    if not isinstance(value, dict):
        raise CaptureClientError("El archivo de metadatos debe contener un objeto JSON.")
    return value


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = _build_parser().parse_args(argv)
    outbox = CaptureOutbox(args.db)

    try:
        if args.command == "enqueue":
            outbox.enqueue(
                _load_metadata(args.metadata),
                image_path=args.image,
            )
            print(f"Captura agregada. Pendientes: {outbox.count()}")
            return 0

        api_url = os.getenv("AZA_CAPTURE_API_URL", "").strip()
        api_key = os.getenv("AZA_CAPTURE_API_KEY", "")
        if args.command == "sync":
            result = sync_once(outbox, api_url, api_key, args.timeout)
            print(
                f"Enviadas: {result['sent']}; fallidas: {result['failed']}; "
                f"pendientes: {result['pending']}"
            )
            return 0 if result["pending"] == 0 else 1

        if args.interval <= 0 or args.timeout <= 0:
            raise CaptureClientError("El intervalo y el timeout deben ser mayores que cero.")
        _validate_endpoint(api_url, api_key)
        _logger.info("Vigilando la cola; reintento cada %s segundos.", args.interval)
        while True:
            try:
                result = sync_once(outbox, api_url, api_key, args.timeout)
                if result["sent"]:
                    print(
                        f"Enviadas: {result['sent']}; pendientes: {result['pending']}",
                        flush=True,
                    )
            except CaptureClientError as error:
                _logger.warning("La cola sigue pendiente: %s", error)
            time.sleep(args.interval)
    except CaptureClientError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nVigilancia detenida. Las capturas pendientes se conservaron.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
