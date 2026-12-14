import os
import json
import secrets
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / ".env")


def _image_directory() -> Path:
    configured = Path(os.getenv("AZA_IMAGE_DIR", str(ROOT_DIR / "data" / "images")))
    if not configured.is_absolute():
        configured = ROOT_DIR / configured
    return configured.resolve()


def _database_path() -> Path:
    configured = Path(
        os.getenv("AZA_DATABASE_PATH", str(ROOT_DIR / "data" / "aza_trazabilidad.sqlite3"))
    )
    if not configured.is_absolute():
        configured = ROOT_DIR / configured
    return configured.resolve()


class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY") or secrets.token_urlsafe(48)
    DATABASE_PATH = _database_path()
    DEVICE_KEYS = json.loads(os.getenv("AZA_DEVICE_KEYS","[]"))
    CAPTURE_API_KEY = os.getenv("AZA_CAPTURE_API_KEY", "")
    IMAGE_DIR = _image_directory()
    CAPTURE_OUTBOX_PATH = Path(
        os.getenv("AZA_CAPTURE_OUTBOX_PATH", str(IMAGE_DIR.parent / "capture_outbox.sqlite3"))
    )
    MAX_CONTENT_LENGTH = 12 * 1024 * 1024
    MAX_IMAGE_SIZE = 10 * 1024 * 1024
    LOGIN_GUARD = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() in {"1", "true", "yes"}
