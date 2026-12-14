"""Genera los archivos SQL de siembra para Cloudflare D1.

Replica los datos de demo.py del proyecto (3 recetas, 3 lotes, 6 batches,
3 operadores y 540 inspecciones) más los catálogos internos que crea
inicializar_db(): roles, permisos, configuración y migraciones.

Uso:
    python cloudflare/generate_seed.py
"""
from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

HERE = Path(__file__).resolve().parent
OUT_BASE = HERE / "seed_base.sql"
OUT_DEMO = HERE / "seed_demo.sql"
CREDENTIALS = HERE / "credenciales-demo.txt"

PERMISSIONS = {
    "operator": ("inspections.read", "observations.create", "events.read"),
    "supervisor": (
        "inspections.read", "observations.create", "events.read",
        "reports.read", "traceability.read",
    ),
    "admin": (
        "inspections.read", "observations.create", "events.read",
        "reports.read", "traceability.read", "users.manage",
        "roles.manage", "recipes.manage", "lots.manage",
        "inspections.status.update", "retention.manage",
    ),
}

MIGRATIONS = (
    ("001_initial_schema", "Esquema inicial de AZA Trazabilidad"),
    ("002_image_retention_audit", "Asociación de la auditoría de limpieza a inspecciones"),
    ("003_login_attempt_lockout", "Bloqueo temporal tras intentos fallidos de inicio de sesión"),
    ("004_recipe_wire_rod_and_admin_settings", "Material de alambrón en recetas y configuración administrativa"),
    ("005_inspection_retention_archive", "Archivo y restauración de inspecciones en Retención"),
    ("006_inspection_retention_delete", "Eliminación permanente de inspecciones archivadas"),
    ("007_es4", "Versiones de receta, perfil, índices y controles de integridad"),
)


def q(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def chunks(rows, size=100):
    for start in range(0, len(rows), size):
        yield rows[start:start + size]


def build_base() -> tuple[str, str]:
    admin_password = os.getenv("AZA_SEED_ADMIN_PASSWORD", "").strip()
    if len(admin_password) < 12:
        admin_password = "AzaDemo-" + secrets.token_urlsafe(9)
    operator_passwords = [secrets.token_urlsafe(18) for _ in range(3)]

    lines = ["-- Catálogos internos y usuarios de la demo (Aceros AZA · D1)", ""]
    for role, description in (
        ("operator", "Consulta operativa y registro de observaciones"),
        ("supervisor", "Historial, trazabilidad e indicadores"),
        ("admin", "Administración completa del sistema"),
    ):
        lines.append(
            "INSERT OR IGNORE INTO roles(name,description) VALUES "
            f"({q(role)},{q(description)});"
        )

    codes = sorted({code for values in PERMISSIONS.values() for code in values})
    for code in codes:
        description = code.replace(".", " ").capitalize()
        lines.append(
            "INSERT OR IGNORE INTO permissions(code,description) VALUES "
            f"({q(code)},{q(description)});"
        )

    for role, values in PERMISSIONS.items():
        for code in values:
            lines.append(
                "INSERT OR IGNORE INTO role_permissions(role_id,permission_id) "
                f"SELECT r.id,p.id FROM roles r,permissions p WHERE r.name={q(role)} AND p.code={q(code)};"
            )

    for key, value in (
        ("image_retention_days", "365"),
        ("image_retention_enabled", "1"),
        ("login_max_attempts", "3"),
        ("login_lock_minutes", "5"),
        ("batch_code_sequence", "0"),
    ):
        lines.append(
            "INSERT OR IGNORE INTO app_settings(setting_key,setting_value) VALUES "
            f"({q(key)},{q(value)});"
        )

    for version, description in MIGRATIONS:
        lines.append(
            "INSERT OR IGNORE INTO schema_migrations(version,description) VALUES "
            f"({q(version)},{q(description)});"
        )

    lines.append("")
    lines.append("-- Usuarios demo: admin + operador1..3")
    lines.append(
        "INSERT OR IGNORE INTO users(id,username,password_hash,display_name) VALUES "
        f"(1,'admin',{q(generate_password_hash(admin_password, method='scrypt'))},'Administrador demo');"
    )
    for index, password in enumerate(operator_passwords, start=1):
        lines.append(
            "INSERT OR IGNORE INTO users(id,username,password_hash,display_name) VALUES "
            f"({index + 1},'operador{index}',{q(generate_password_hash(password, method='scrypt'))},'Operador demo {index}');"
        )
    lines.append(
        "INSERT OR IGNORE INTO user_roles(user_id,role_id) "
        "SELECT 1,id FROM roles WHERE name='admin';"
    )
    for index in range(1, 4):
        lines.append(
            "INSERT OR IGNORE INTO user_roles(user_id,role_id) "
            f"SELECT {index + 1},id FROM roles WHERE name='operator';"
        )

    CREDENTIALS.write_text(
        "Credenciales SOLO para la demo de Aceros AZA en Cloudflare D1.\n"
        "No uses esta base para datos reales.\n\n"
        f"admin / {admin_password}\n"
        "operador1..3: contraseñas aleatorias no utilizables (solo para trazabilidad).\n",
        encoding="utf-8",
    )
    return "\n".join(lines) + "\n", admin_password


def build_demo() -> str:
    now = datetime.now().replace(microsecond=0)
    lines = ["-- Datos de demostración (equivalentes a demo.py) · Aceros AZA · D1", ""]

    recipes = [
        (i, f"R-0{i}", 8 + i, 10 + i, 9 + i, 5 + i, 95)
        for i in range(1, 4)
    ]
    lines.append(
        "INSERT OR IGNORE INTO recipes(id,name,min_angle,max_angle,ideal,diameter,billet_yield,wire_rod_material,wire_rod_grade) VALUES "
        + ",".join(
            f"({q(r[0])},{q(r[1])},{q(r[2])},{q(r[3])},{q(r[4])},{q(r[5])},{q(r[6])},'Acero al carbono','Demo')"
            for r in recipes
        )
        + ";"
    )
    lines.append(
        "INSERT OR IGNORE INTO lots(id,code) VALUES "
        + ",".join(f"({i},{q(f'L-0{i}')})" for i in range(1, 4))
        + ";"
    )

    batches = []
    batch_ids = {}
    batch_id = 1
    for i in range(1, 4):
        for j in range(2):
            code = f"B-{i}{j}"
            batch_ids[(i, j)] = batch_id
            batches.append((batch_id, code, i))
            batch_id += 1
    lines.append(
        "INSERT OR IGNORE INTO batches(id,code,lot_id) VALUES "
        + ",".join(f"({b[0]},{q(b[1])},{b[2]})" for b in batches)
        + ";"
    )

    inspections = []
    events = []
    for k in range(540):
        i = 1 + (k // 6) % 3
        dt = now - timedelta(minutes=40 * k)
        recipe_name = f"R-0{i}" if k % 23 != 7 else "Pendiente"
        angle = 9 + i + (3 if k % (4 + dt.day % 5) == 1 else 0)
        operator_id = 1 + (k // 2) % 3 + 1  # operador1 = id 2
        photo = f"demo/captura{k}.png" if k < 6 else None
        inspection_id = k + 1
        if recipe_name == "Pendiente":
            status = "review"
            recipe_id = None
        else:
            recipe_id = i
            status = "accepted" if 8 + i <= angle <= 10 + i else "rejected"
        inspections.append(
            (
                inspection_id,
                f"DEMO-{k:04}",
                dt.isoformat(sep=" "),
                "ABC"[dt.hour // 8],
                recipe_id,
                i,
                batch_ids[(i, k % 2)],
                operator_id,
                angle,
                status,
                photo,
            )
        )
        if status == "rejected":
            events.append(
                (inspection_id, "inspection_rejected", "La medición está fuera de la tolerancia de la receta.")
            )
        elif status == "review":
            events.append(
                (inspection_id, "recipe_unavailable", "Receta inexistente o inactiva; requiere revisión.")
            )

    for group in chunks(inspections):
        lines.append(
            "INSERT OR IGNORE INTO inspections(id,external_id,inspected_at,shift_name,recipe_id,lot_id,batch_id,operator_id,measured_angle,status,image_path) VALUES "
            + ",".join(
                "(" + ",".join(q(value) for value in row) + ")" for row in group
            )
            + ";"
        )
    for group in chunks(events):
        lines.append(
            "INSERT OR IGNORE INTO events(inspection_id,event_type,message) VALUES "
            + ",".join("(" + ",".join(q(value) for value in row) + ")" for row in group)
            + ";"
        )
    return "\n".join(lines) + "\n"


def main() -> None:
    base_sql, admin_password = build_base()
    OUT_BASE.write_text(base_sql, encoding="utf-8")
    OUT_DEMO.write_text(build_demo(), encoding="utf-8")
    print(f"Generado: {OUT_BASE.name} ({OUT_BASE.stat().st_size} bytes)")
    print(f"Generado: {OUT_DEMO.name} ({OUT_DEMO.stat().st_size} bytes)")
    print(f"Administrador demo: admin / {admin_password}")
    print(f"Credenciales guardadas en: {CREDENTIALS}")


if __name__ == "__main__":
    main()
