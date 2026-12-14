"""Demuestra CRUD contra la base Aceros AZA en Cloudflare D1.

Crea un lote temporal, lo lee, actualiza su producto, comprueba el cambio
y lo elimina. Deja evidencia en evidencias/d1_crud.txt.

Uso:
    python cloudflare/crud_demo.py
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from pathlib import Path

import d1

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EVIDENCE = ROOT / "evidencias" / "d1_crud.txt"


def run(token, account, database_id) -> list[str]:
    code = "CRUD-" + secrets.token_hex(4).upper()
    log = []

    created = d1.query(
        token, account, database_id,
        "INSERT INTO lots(code,product) VALUES(?,?) RETURNING id,code,product",
        [code, "Producto inicial"],
    )
    row = created[0]["results"][0]
    lot_id = int(row["id"])
    log.append(f"CREATE: lote {row['code']} id={lot_id} producto={row['product']}")

    read = d1.query(
        token, account, database_id,
        "SELECT id,code,product FROM lots WHERE id=?", [lot_id],
    )
    row = read[0]["results"][0]
    log.append(f"READ:   lote {row['code']} producto={row['product']}")

    updated = d1.query(
        token, account, database_id,
        "UPDATE lots SET product=? WHERE id=? RETURNING id,code,product",
        ["Producto actualizado", lot_id],
    )
    row = updated[0]["results"][0]
    log.append(f"UPDATE: lote {row['code']} producto={row['product']}")

    deleted = d1.query(
        token, account, database_id,
        "DELETE FROM lots WHERE id=? RETURNING id", [lot_id],
    )
    log.append(f"DELETE: lote id={lot_id} eliminado={bool(deleted[0]['results'])}")

    remaining = d1.query(
        token, account, database_id,
        "SELECT COUNT(*) AS n FROM lots WHERE id=?", [lot_id],
    )
    log.append(f"VERIFY: filas restantes={remaining[0]['results'][0]['n']}")
    return log


def main() -> int:
    token, account, name = d1.config()
    database = d1.find_or_create_database(token, account, name)
    database_id = database["uuid"]
    log = run(token, account, database_id)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    report = (
        "Aceros AZA · CRUD contra Cloudflare D1\n"
        f"Fecha UTC: {stamp}\n"
        f"Base: {name} ({database_id})\n\n"
        + "\n".join(log) + "\n"
    )
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(report, encoding="utf-8")
    print(report)
    print(f"Evidencia escrita en {EVIDENCE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
