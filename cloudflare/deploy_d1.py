"""Crea y siembra la base Aceros AZA en Cloudflare D1.

Pasos:
  1. Busca la base D1 por nombre o la crea.
  2. Importa cloudflare/schema.d1.sql si está vacía.
  3. Importa cloudflare/seed_base.sql y cloudflare/seed_demo.sql.
  4. Verifica conteos y deja evidencia en evidencias/d1.txt.

Uso:
    python cloudflare/deploy_d1.py            # crear/sembrar si hace falta
    python cloudflare/deploy_d1.py --verify   # solo verificar
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

import d1

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EVIDENCE = ROOT / "evidencias" / "d1.txt"

EXPECTED = {
    "roles": 3,
    "permissions": 11,
    "users": 4,
    "recipes": 3,
    "lots": 3,
    "batches": 6,
    "inspections": 540,
}


def count(token, account, database_id, table: str) -> int:
    rows = d1.query(token, account, database_id, f"SELECT COUNT(*) AS n FROM {table}")
    return int(rows[0]["results"][0]["n"])


def table_exists(token, account, database_id, table: str) -> bool:
    rows = d1.query(
        token,
        account,
        database_id,
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        [table],
    )
    return bool(rows[0]["results"])


def import_file(token, account, database_id, path: Path) -> None:
    print(f"  importando {path.name} ({path.stat().st_size} bytes)...")
    d1.import_sql(token, account, database_id, path)
    print(f"  {path.name}: OK")


def verify(token, account, database_id) -> list[str]:
    lines = []
    for table, expected in EXPECTED.items():
        actual = count(token, account, database_id, table)
        state = "OK" if actual == expected else f"ESPERADO {expected}"
        lines.append(f"{table}: {actual} ({state})")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true", help="Solo verificar conteos")
    parser.add_argument("--schema-only", action="store_true", help="Solo crear tablas")
    args = parser.parse_args()

    token, account, name = d1.config()
    print(f"Cuenta Cloudflare: {account}")
    database = d1.find_or_create_database(token, account, name)
    database_id = database["uuid"]
    print(f"Base D1: {name} ({database_id})")

    if not args.verify:
        if not table_exists(token, account, database_id, "inspections"):
            import_file(token, account, database_id, HERE / "schema.d1.sql")
        else:
            print("  esquema ya presente; no se reimporta")

        if not args.schema_only and count(token, account, database_id, "users") == 0:
            if not (HERE / "seed_base.sql").is_file() or not (HERE / "seed_demo.sql").is_file():
                raise SystemExit("Faltan seed_base.sql/seed_demo.sql. Ejecuta generate_seed.py.")
            import_file(token, account, database_id, HERE / "seed_base.sql")
            import_file(token, account, database_id, HERE / "seed_demo.sql")
        elif not args.schema_only:
            print("  datos ya presentes; no se reimportan")

    lines = verify(token, account, database_id)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    report = (
        "Aceros AZA · Base de datos en Cloudflare D1\n"
        f"Fecha UTC: {stamp}\n"
        f"Cuenta: {account}\n"
        f"Base: {name}\n"
        f"UUID: {database_id}\n\n"
        "Conteos:\n" + "\n".join(lines) + "\n"
    )
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(report, encoding="utf-8")
    print()
    print(report)
    print(f"Evidencia escrita en {EVIDENCE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
