-- Aceros AZA · Esquema para Cloudflare D1
-- Copia de sql/schema.sql sin PRAGMA foreign_keys=ON (D1 siempre aplica claves foráneas).
CREATE TABLE IF NOT EXISTS schema_migrations (
        version TEXT PRIMARY KEY,
        description TEXT NOT NULL,
        applied_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
CREATE TABLE IF NOT EXISTS roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        description TEXT NOT NULL DEFAULT ''
    );
CREATE TABLE IF NOT EXISTS permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        description TEXT NOT NULL DEFAULT ''
    );
CREATE TABLE IF NOT EXISTS role_permissions (
        role_id INTEGER NOT NULL,
        permission_id INTEGER NOT NULL,
        PRIMARY KEY (role_id, permission_id),
        FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE CASCADE,
        FOREIGN KEY (permission_id) REFERENCES permissions(id) ON DELETE CASCADE
    );
CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
        failed_login_attempts INTEGER NOT NULL DEFAULT 0,
        locked_until DATETIME NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    , display_name TEXT NOT NULL DEFAULT '', session_version INTEGER NOT NULL DEFAULT 0, recovery_digest TEXT, recovery_until INTEGER);
CREATE TABLE IF NOT EXISTS user_roles (
        user_id INTEGER NOT NULL,
        role_id INTEGER NOT NULL,
        PRIMARY KEY (user_id, role_id),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (role_id) REFERENCES roles(id) ON DELETE RESTRICT
    );
CREATE TABLE IF NOT EXISTS recipes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        min_angle REAL NOT NULL,
        max_angle REAL NOT NULL,
        wire_rod_material TEXT NOT NULL DEFAULT '',
        wire_rod_grade TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP, previous_id INTEGER REFERENCES recipes(id), diameter REAL, billet_yield REAL, ideal REAL,
        CHECK (min_angle <= max_angle)
    );
CREATE TABLE IF NOT EXISTS lots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        product TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
CREATE TABLE IF NOT EXISTS batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        lot_id INTEGER NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (lot_id) REFERENCES lots(id) ON DELETE SET NULL
    );
CREATE TABLE IF NOT EXISTS inspections (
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
    );
CREATE TABLE IF NOT EXISTS observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        body TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE CASCADE,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT
    );
CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NULL,
        event_type TEXT NOT NULL,
        message TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL
    );
CREATE TABLE IF NOT EXISTS app_settings (
        setting_key TEXT PRIMARY KEY,
        setting_value TEXT NOT NULL
    );
CREATE TABLE IF NOT EXISTS deletion_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NULL,
        image_path TEXT NOT NULL,
        deleted_by INTEGER NULL,
        deleted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL,
        FOREIGN KEY (deleted_by) REFERENCES users(id) ON DELETE SET NULL
    );
CREATE TABLE IF NOT EXISTS inspection_retention_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inspection_id INTEGER NULL,
        external_id TEXT NULL,
        action TEXT NOT NULL CHECK (action IN ('archived', 'restored', 'deleted')),
        performed_by INTEGER NULL,
        performed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (inspection_id) REFERENCES inspections(id) ON DELETE SET NULL,
        FOREIGN KEY (performed_by) REFERENCES users(id) ON DELETE SET NULL
    );
CREATE INDEX IF NOT EXISTS idx_inspections_date ON inspections(inspected_at);
CREATE INDEX IF NOT EXISTS idx_inspections_status_date ON inspections(status, inspected_at);
CREATE INDEX IF NOT EXISTS idx_inspections_recipe_id ON inspections(recipe_id);
CREATE INDEX IF NOT EXISTS idx_inspections_lot_id ON inspections(lot_id);
CREATE INDEX IF NOT EXISTS idx_inspections_batch_id ON inspections(batch_id);
CREATE TRIGGER IF NOT EXISTS keep_lot BEFORE UPDATE OF lot_id ON batches
                WHEN NEW.lot_id IS NOT OLD.lot_id AND EXISTS(SELECT 1 FROM inspections WHERE batch_id=OLD.id)
                BEGIN SELECT RAISE(ABORT,'Batch con historial'); END;
CREATE TRIGGER IF NOT EXISTS valid_pair BEFORE INSERT ON inspections
                WHEN NEW.batch_id IS NOT NULL AND NOT EXISTS
                (SELECT 1 FROM batches WHERE id=NEW.batch_id AND lot_id IS NEW.lot_id)
                BEGIN SELECT RAISE(ABORT,'Lote incompatible'); END;
CREATE TRIGGER IF NOT EXISTS immutable_limits BEFORE UPDATE OF min_angle,max_angle ON recipes
                WHEN NEW.min_angle IS NOT OLD.min_angle OR NEW.max_angle IS NOT OLD.max_angle
                BEGIN SELECT RAISE(ABORT,'Cree una nueva versión'); END;
CREATE TRIGGER IF NOT EXISTS locked_event AFTER UPDATE OF locked_until ON users
                WHEN NEW.locked_until IS NOT NULL AND OLD.locked_until IS NOT NEW.locked_until
                BEGIN INSERT INTO events(event_type,message) VALUES('login_locked','Cuenta bloqueada #' || NEW.id); END;
CREATE INDEX IF NOT EXISTS idx_inspections_archive ON inspections(archived_at, inspected_at);
CREATE TRIGGER IF NOT EXISTS invalidate_sessions AFTER UPDATE OF password_hash ON users
                BEGIN UPDATE users SET session_version=session_version+1,recovery_digest=NULL,recovery_until=NULL
                WHERE id=NEW.id; END;
