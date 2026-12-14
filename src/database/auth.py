import hmac
import os
from werkzeug.security import check_password_hash, generate_password_hash


def hash_password(password: str) -> str:
    return generate_password_hash(password, method="scrypt")


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        return check_password_hash(stored_hash, password)
    except (ValueError, TypeError):
        return False


def bootstrap_admin(connection, username: str | None = None, password: str | None = None) -> None:
    username = (username if username is not None else os.getenv("AZA_ADMIN_USERNAME", "")).strip()
    password = password if password is not None else os.getenv("AZA_ADMIN_PASSWORD", "")
    if not username and not password:
        return
    if not username or len(password) < 12:
        raise RuntimeError(
            "Para crear el administrador inicial, configure AZA_ADMIN_USERNAME "
            "y AZA_ADMIN_PASSWORD con al menos 12 caracteres."
        )
    cursor = connection.cursor()
    cursor.execute("SELECT id FROM users WHERE username=%s", (username,))
    row = cursor.fetchone()
    if row:
        cursor.close()
        return
    cursor.execute(
        "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
        (username, hash_password(password)),
    )
    user_id = cursor.lastrowid
    cursor.execute("SELECT id FROM roles WHERE name='admin'")
    role_id = cursor.fetchone()[0]
    cursor.execute("INSERT INTO user_roles (user_id, role_id) VALUES (%s, %s)", (user_id, role_id))
    cursor.close()


def api_key_matches(candidate: str, configured: str) -> bool:
    return bool(configured) and hmac.compare_digest(candidate, configured)
