import logging
import os
import sqlite3
import sys

from flask import Flask

from src.core.config import Config
from src.database.auth import bootstrap_admin
from src.database.connection import close_db, transaction
from src.database.models import inicializar_db
from src.results_retention import start_retention_scheduler
from src.web.routes import bp


def _should_run_desktop() -> bool:
    raw_args = sys.argv[1:]
    if "--server" in raw_args or "-s" in raw_args:
        return False
    if "--desktop" in raw_args or "--app" in raw_args or "-d" in raw_args:
        return True

    value = os.getenv("AZA_RUN_MODE", "").strip().lower()
    if value in {"server", "web", "browser"}:
        return False
    if value in {"desktop", "app", "window"}:
        return True
    return True


def create_app(config_object=Config) -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(config_object)
    app.register_blueprint(bp)
    app.teardown_appcontext(close_db)

    with app.app_context():
        inicializar_db()
        with transaction() as connection:
            bootstrap_admin(connection)

    start_retention_scheduler(app)

    @app.errorhandler(sqlite3.Error)
    def database_error(error):
        logging.getLogger(__name__).exception("Error al consultar SQLite: %s", error)
        return "Error de base de datos. Revise el registro de la aplicación.", 503

    return app


app = create_app()


if __name__ == "__main__":
    if _should_run_desktop():
        try:
            from src.desktop import main as run_desktop
        except RuntimeError as error:
            logging.getLogger(__name__).error("No se pudo iniciar la ventana de escritorio: %s", error)
            raise
        run_desktop(app)
    else:
        app.run(
            host=os.getenv("AZA_HOST", "127.0.0.1"),
            port=int(os.getenv("AZA_PORT", "5000")),
            debug=False,
        )
