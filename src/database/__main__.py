from flask import Flask

from src.core.config import Config
from src.database.auth import bootstrap_admin
from src.database.connection import transaction
from src.database.models import inicializar_db


def main() -> None:
    app = Flask(__name__)
    app.config.from_object(Config)

    with app.app_context():
        inicializar_db()
        with transaction() as connection:
            bootstrap_admin(connection)

    print(f"Tablas y permisos iniciales creados o verificados en '{Config.DATABASE_PATH}'.")


if __name__ == "__main__":
    main()
