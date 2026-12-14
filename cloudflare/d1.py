"""Cliente mínimo de Cloudflare D1 por API REST (solo biblioteca estándar).

Variables de entorno (o archivo cloudflare/.env):
  CLOUDFLARE_API_TOKEN   Token con permiso D1:Edit (y Account:Read)
  CLOUDFLARE_ACCOUNT_ID  ID de la cuenta de Cloudflare
  D1_DATABASE_NAME       Nombre de la base (por defecto aceros_aza)
"""
from __future__ import annotations

import json
import mimetypes
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

API = "https://api.cloudflare.com/client/v4"
HERE = Path(__file__).resolve().parent


def load_env(path: Path | None = None) -> None:
    path = path or (HERE / ".env")
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


def config() -> tuple[str, str, str]:
    load_env()
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    name = os.getenv("D1_DATABASE_NAME", "aceros_aza").strip()
    if not token or not account:
        raise SystemExit(
            "Faltan CLOUDFLARE_API_TOKEN y/o CLOUDFLARE_ACCOUNT_ID. "
            "Cópialos a cloudflare/.env o expórtalos en el entorno."
        )
    return token, account, name


def _request(method: str, path: str, token: str, data: bytes | None = None,
             content_type: str | None = None) -> dict:
    request = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type or "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Cloudflare HTTP {error.code}: {body}") from error
    if not payload.get("success", False):
        raise RuntimeError(f"Cloudflare rechazó la operación: {payload.get('errors')}")
    return payload


def list_databases(token: str, account: str, name: str | None = None) -> list[dict]:
    path = f"/accounts/{account}/d1/database"
    if name:
        path += f"?name={urllib.parse.quote(name)}"
    return _request("GET", path, token).get("result") or []


def find_or_create_database(token: str, account: str, name: str) -> dict:
    for database in list_databases(token, account, name):
        if database.get("name") == name:
            return database
    payload = json.dumps({"name": name}).encode("utf-8")
    created = _request("POST", f"/accounts/{account}/d1/database", token, payload)
    return created["result"]


def query(token: str, account: str, database_id: str, sql: str,
          params: list | None = None) -> list[dict]:
    body = json.dumps({"sql": sql, "params": params or []}).encode("utf-8")
    payload = _request(
        "POST",
        f"/accounts/{account}/d1/database/{database_id}/query",
        token,
        body,
    )
    return payload.get("result") or []


def import_sql(token: str, account: str, database_id: str, sql_path: Path) -> dict:
    boundary = "----aza" + uuid.uuid4().hex
    filename = sql_path.name
    file_type = mimetypes.guess_type(filename)[0] or "application/sql"
    content = sql_path.read_bytes()
    parts = [
        f"--{boundary}\r\n".encode(),
        (
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {file_type}\r\n\r\n"
        ).encode(),
        content,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    return _request(
        "POST",
        f"/accounts/{account}/d1/database/{database_id}/import",
        token,
        b"".join(parts),
        content_type=f"multipart/form-data; boundary={boundary}",
    )
