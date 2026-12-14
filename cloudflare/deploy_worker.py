"""Despliega el Worker de demostración Aceros AZA sobre Cloudflare D1.

Requiere CLOUDFLARE_API_TOKEN con permisos:
  Account → Workers Scripts → Edit
  Account → D1 → Edit
  Account → Account Settings → Read

Uso:
    python cloudflare/deploy_worker.py
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import d1

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "worker" / "worker.js"
SCRIPT_NAME = "aceros-aza"


def _api(method: str, path: str, token: str, data: bytes | None = None,
         content_type: str = "application/json") -> dict:
    return d1._request(method, path, token, data, content_type)


def upload(token: str, account: str, database_id: str) -> dict:
    boundary = "----aza" + uuid.uuid4().hex
    metadata = {
        "main_module": "worker.js",
        "compatibility_date": "2026-01-01",
        "bindings": [
            {"type": "d1", "name": "DB", "id": database_id},
        ],
    }
    code = SCRIPT.read_bytes()
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="metadata"\r\n',
        b"Content-Type: application/json\r\n\r\n",
        json.dumps(metadata).encode(),
        f"\r\n--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n',
        b"Content-Type: application/javascript+module\r\n\r\n",
        code,
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    return _api(
        "PUT",
        f"/accounts/{account}/workers/scripts/{SCRIPT_NAME}",
        token,
        body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )


def subdomain(token: str, account: str) -> str:
    payload = _api("GET", f"/accounts/{account}/workers/subdomain", token)
    value = (payload.get("result") or {}).get("subdomain")
    if not value:
        raise SystemExit(
            "La cuenta no tiene subdominio workers.dev. Créalo en "
            "Cloudflare → Workers & Pages → Change subdomain."
        )
    return value


def main() -> int:
    token, account, name = d1.config()
    database = d1.find_or_create_database(token, account, name)
    database_id = database["uuid"]
    print(f"Base D1: {name} ({database_id})")

    print("Subiendo Worker...")
    upload(token, account, database_id)
    print("Worker subido.")

    _api(
        "POST",
        f"/accounts/{account}/workers/scripts/{SCRIPT_NAME}/subdomain",
        token,
        json.dumps({"enabled": True}).encode(),
    )
    domain = subdomain(token, account)
    url = f"https://{SCRIPT_NAME}.{domain}.workers.dev"
    print(f"URL pública: {url}")

    evidence = HERE.parent / "evidencias" / "d1_web.txt"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text(
        "Aceros AZA · Demo web sobre Cloudflare D1\n"
        f"Worker: {SCRIPT_NAME}\n"
        f"Base: {name} ({database_id})\n"
        f"URL: {url}\n"
        "Rutas: / (página), /api/health, /api/stats, /api/lots, /api/inspections\n",
        encoding="utf-8",
    )
    print(f"Evidencia escrita en {evidence}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
