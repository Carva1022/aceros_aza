import logging
import sqlite3

from src.database.connection import transaction

logger = logging.getLogger(__name__)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS schema_migrations (
        version TEXT PRIMARY KEY,
        description TEXT NOT NULL,
        applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        description TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        description TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS role_permissions (
        role_id INTEGER NOT NULL,
        permission_id INTEGER NOT NULL,
        PRIMARY KEY (role_id, permission_id),
        FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE,
        FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
        failed_login_attempts INTEGER NOT NULL DEFAULT 0,
        locked_until DATETIME NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS user_roles (
        user_id INTEGER NOT NULL,
        role_id INTEGER NOT NULL,
        PRIMARY KEY (user_id, role_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS recipes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        min_angle REAL NOT NULL,
        max_angle REAL NOT NULL,
        wire_rod_material TEXT NOT NULL DEFAULT '',
        wire_rod_grade TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CHECK (min_angle <= max_angle)
    )""",
    """CREATE TABLE IF NOT EXISTS lots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        product TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE IF NOT EXISTS batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        lot_id INTEGER NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (lot_id) REFERENCES lots(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS inspections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        external_id TEXT NULL UNIQUE,
        inspected_at DATETIME NOT NULL,
        shift_name TEXT NOT NULL DEFAULT '',
        recipe_id INTEGER NULL,
        lot_id INTEGER NULL,
        batch_id INTEGER NULL,
        operator_id INTEGER NULL,
        measured_angle REAL NULL,
        status TEXT NOT NULL CHECK (status IN ('accepted', 'rejected', 'review')),
        image_path TEXT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        archived_at TIMESTAMP NULL,
        archived_by INTEGER NULL,
        FOREIGN KEY (recipe_id) REFERENCES recipes(id) ON DELETE SET NULL,
        FOREIGN KEY (lot_id) REFERENCES lots(id) ON DELETE SET NULL,
        FOREIGN KEY (batch_id) REFERENCES batches(id) ON DELETE SET NULL,
        FOREIGN KEY (operator_id) REFERENCES users(id) ON DELETE SET NULL,
        FOREIGN KEY (archived_by) REFERENCES users(id) ON DELETE SET NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_inspections_date ON inspections(inspected_at)",
    "CREATE INDEX IF NOT EXISTS idx_inspections_status_date ON inspections(status, inspected_at)",
    """CREATE TABLE IF NOT EXISTS observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        body TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE CASCADE,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NULL,
        event_type TEXT NOT NULL,
        message TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS app_settings (
        setting_key TEXT PRIMARY KEY,
        setting_value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS deletion_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NULL,
        image_path TEXT NOT NULL,
        deleted_by INTEGER NULL,
        deleted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL,
        FOREIGN KEY (deleted_by) REFERENCES users(id) ON DELETE SET NULL
    )""",
    """CREATE TABLE IF NOT EXISTS inspection_retention_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NULL,
        external_id TEXT NULL,
        action TEXT NOT NULL CHECK (action IN ('archived', 'restored', 'deleted')),
        performed_by INTEGER NULL,
        performed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL,
        FOREIGN KEY (performed_by) REFERENCES users(id) ON DELETE SET NULL
    )""",
)

_PERMISSIONS = {
    "operator": ("inspections.read", "observations.create", "events.read"),
    "supervisor": (
        "inspections.read", "observations.create", "events.read",
        "reports.read", "traceability.read",
    ),
    "admin": (
        "inspections.read", "observations.create", "events.read",
        "reports.read", "traceability.read", "users.manage",
        "roles.manage", "recipes.manage", "lots.manage",
        "inspections.status.update",
        "retention.manage",
    ),
}


def inicializar_db() -> None:
    """Create the SQLite schema and seed the built-in roles and settings."""
    try:
        with transaction() as connection:
            cursor = connection.cursor()
            for statement in _SCHEMA:
                cursor.execute(statement)

            for table, fields in {
                "recipes": {"previous_id": "INTEGER REFERENCES recipes(id)",
                            "diameter": "REAL", "billet_yield": "REAL", "ideal": "REAL"},
                "users": {"session_version": "INTEGER NOT NULL DEFAULT 0", "recovery_digest": "TEXT",
                          "recovery_until": "INTEGER", "display_name": "TEXT NOT NULL DEFAULT ''"},
            }.items():
                existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
                for name, definition in fields.items():
                    if name not in existing:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS invalidate_sessions AFTER UPDATE OF password_hash ON users
                BEGIN UPDATE users SET session_version=session_version+1,recovery_digest=NULL,recovery_until=NULL
                WHERE id=NEW.id; END""")
            for field in ("recipe_id", "lot_id", "batch_id"):
                connection.execute(f"CREATE INDEX IF NOT EXISTS idx_inspections_{field} ON inspections({field})")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS keep_lot BEFORE UPDATE OF lot_id ON batches
                WHEN NEW.lot_id IS NOT OLD.lot_id AND EXISTS(SELECT 1 FROM inspections WHERE batch_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Batch con historial'); END""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS valid_pair BEFORE INSERT ON inspections
                WHEN NEW.batch_id IS NOT NULL AND NOT EXISTS
                (SELECT 1 FROM batches WHERE id=NEW.batch_id AND lot_id IS NEW.lot_id)
                BEGIN SELECT RAISE(ABORT,'Lote incompatible'); END""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS immutable_limits BEFORE UPDATE OF min_angle,max_angle ON recipes
                WHEN NEW.min_angle IS NOT OLD.min_angle OR NEW.max_angle IS NOT OLD.max_angle
                BEGIN SELECT RAISE(ABORT,'Cree una nueva versión'); END""")
            connection.execute("""CREATE TRIGGER IF NOT EXISTS locked_event AFTER UPDATE OF locked_until ON users
                WHEN NEW.locked_until IS NOT NULL AND OLD.locked_until IS NOT NEW.locked_until
                BEGIN INSERT INTO events(event_type,message) VALUES('login_locked','Cuenta bloqueada #' || NEW.id); END""")
            cursor.execute("PRAGMA table_info(inspections)")
            inspection_columns = {row[1] for row in cursor.fetchall()}
            if "archived_at" not in inspection_columns:
                cursor.execute(
                    "ALTER TABLE inspections ADD COLUMN archived_at TIMESTAMP NULL"
                )
            if "archived_by" not in inspection_columns:
                cursor.execute(
                    "ALTER TABLE inspections ADD COLUMN archived_by INTEGER NULL "
                    "REFERENCES users(id) ON DELETE SET NULL"
                )
            cursor.execute(
                "SELECT sql FROM sqlite_master "
                "WHERE type='table' AND name='inspection_retention_log'"
            )
            retention_log_schema = cursor.fetchone()[0]
            if "'deleted'" not in retention_log_schema:
                cursor.execute(
                    "CREATE TABLE inspection_retention_log_new ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "inspection_id INTEGER NULL, external_id TEXT NULL, "
                    "action TEXT NOT NULL CHECK "
                    "(action IN ('archived', 'restored', 'deleted')), "
                    "performed_by INTEGER NULL, "
                    "performed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                    "FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL, "
                    "FOREIGN KEY (performed_by) REFERENCES users(id) ON DELETE SET NULL)"
                )
                cursor.execute(
                    "INSERT INTO inspection_retention_log_new "
                    "(id, inspection_id, external_id, action, performed_by, performed_at) "
                    "SELECT id, inspection_id, external_id, action, performed_by, performed_at "
                    "FROM inspection_retention_log"
                )
                cursor.execute("DROP TABLE inspection_retention_log")
                cursor.execute(
                    "ALTER TABLE inspection_retention_log_new "
                    "RENAME TO inspection_retention_log"
                )
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_inspections_archive "
                "ON inspections(archived_at, inspected_at)"
            )

            for role, description in (
                ("operator", "Consulta operativa y registro de observaciones"),
                ("supervisor", "Historial, trazabilidad e indicadores"),
                ("admin", "Administración completa del sistema"),
            ):
                cursor.execute(
                    "INSERT INTO roles (name, description) VALUES (%s, %s) "
                    "ON CONFLICT(name) DO UPDATE SET description=excluded.description",
                    (role, description),
                )

            for code in sorted({permission for values in _PERMISSIONS.values() for permission in values}):
                cursor.execute(
                    "INSERT OR IGNORE INTO permissions (code, description) VALUES (%s, %s)",
                    (code, code.replace(".", " ").capitalize()),
                )

            for role, permissions in _PERMISSIONS.items():
                cursor.execute("SELECT id FROM roles WHERE name=%s", (role,))
                role_id = cursor.fetchone()[0]
                for permission in permissions:
                    cursor.execute("SELECT id FROM permissions WHERE code=%s", (permission,))
                    permission_id = cursor.fetchone()[0]
                    cursor.execute(
                        "INSERT OR IGNORE INTO role_permissions (role_id, permission_id) "
                        "VALUES (%s, %s)",
                        (role_id, permission_id),
                    )

            cursor.execute(
                "INSERT OR IGNORE INTO app_settings (setting_key, setting_value) VALUES "
                "('image_retention_days', '365'), "
                "('image_retention_enabled', '1'), "
                "('login_max_attempts', '3'), "
                "('login_lock_minutes', '5'), "
                "('batch_code_sequence', '0')"
            )
            for version, description in (
                ("001_initial_schema", "Esquema inicial de AZA Trazabilidad"),
                ("002_image_retention_audit", "Asociación de la auditoría de limpieza a inspecciones"),
                ("003_login_attempt_lockout", "Bloqueo temporal tras intentos fallidos de inicio de sesión"),
                ("004_recipe_wire_rod_and_admin_settings",
                 "Material de alambrón en recetas y configuración administrativa"),
                ("005_inspection_retention_archive",
                 "Archivo y restauración de inspecciones en Retención"),
                ("007_es4", "Versiones de receta, perfil, índices y controles de integridad"),
                ("006_inspection_retention_delete",
                 "Eliminación permanente de inspecciones archivadas"),
            ):
                cursor.execute(
                    "INSERT INTO schema_migrations (version, description) VALUES (%s, %s) "
                    "ON CONFLICT(version) DO UPDATE SET description=excluded.description",
                    (version, description),
                )
            cursor.close()
    except sqlite3.Error:
        logger.exception("No fue posible inicializar el esquema SQLite.")
        raise
