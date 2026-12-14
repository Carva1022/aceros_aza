"""Launch the AZA application in a native PySide6 window."""

import os
import sys
from threading import Thread

from flask import Flask
from werkzeug.serving import make_server


def _ensure_initial_admin(app: Flask) -> bool:
    from PySide6.QtWidgets import (
        QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout,
    )

    from src.database.auth import bootstrap_admin
    from src.database.connection import get_db, transaction

    with app.app_context():
        cursor = get_db().cursor()
        cursor.execute("SELECT COUNT(*) FROM users")
        has_users = cursor.fetchone()[0] > 0
        cursor.close()
    if has_users:
        return True

    class SetupDialog(QDialog):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("Configurar administrador")
            self.setMinimumWidth(390)
            layout = QVBoxLayout(self)
            layout.addWidget(QLabel("Crea la cuenta administradora para comenzar a usar AZA."))
            self.username = QLineEdit()
            self.username.setPlaceholderText("Usuario")
            self.password = QLineEdit()
            self.password.setPlaceholderText("Contraseña (mínimo 12 caracteres)")
            self.password.setEchoMode(QLineEdit.EchoMode.Password)
            self.confirmation = QLineEdit()
            self.confirmation.setPlaceholderText("Repite la contraseña")
            self.confirmation.setEchoMode(QLineEdit.EchoMode.Password)
            layout.addWidget(self.username)
            layout.addWidget(self.password)
            layout.addWidget(self.confirmation)
            self.error = QLabel()
            self.error.setStyleSheet("color: #b42318")
            self.error.setWordWrap(True)
            layout.addWidget(self.error)
            self.buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            )
            self.buttons.accepted.connect(self.accept)
            self.buttons.rejected.connect(self.reject)
            layout.addWidget(self.buttons)

        def accept(self):
            username = self.username.text().strip()
            password = self.password.text()
            if not username or len(username) > 80:
                self.error.setText("Escribe un usuario de hasta 80 caracteres.")
                return
            if len(password) < 12:
                self.error.setText("La contraseña debe tener al menos 12 caracteres.")
                return
            if password != self.confirmation.text():
                self.error.setText("Las contraseñas no coinciden.")
                return
            super().accept()

    dialog = SetupDialog()
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return False
    with app.app_context(), transaction() as connection:
        bootstrap_admin(
            connection,
            username=dialog.username.text().strip(),
            password=dialog.password.text(),
        )
    return True


def main(app: Flask | None = None) -> None:
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QIcon
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication, QMainWindow, QToolBar

    if app is None:
        from src.main import app as flask_app
    else:
        flask_app = app

    qt_app = QApplication.instance() or QApplication(sys.argv)
    if not _ensure_initial_admin(flask_app):
        return

    server = make_server("127.0.0.1", 0, flask_app, threaded=True)
    server_thread = Thread(
        target=server.serve_forever,
        name="aza-desktop-server",
        daemon=True,
    )
    server_thread.start()
    try:
        window = QMainWindow()
        window.setWindowTitle("Aceros AZA · Trazabilidad")
        window.resize(1280, 820)
        logo_path = os.path.join(os.path.dirname(__file__), "static", "logo-aza.png")
        if os.path.isfile(logo_path):
            window.setWindowIcon(QIcon(logo_path))

        toolbar = QToolBar("Navegación")
        toolbar.setMovable(False)
        window.addToolBar(toolbar)
        browser = QWebEngineView(window)
        toolbar.addAction("Atrás", browser.back)
        toolbar.addAction("Adelante", browser.forward)
        toolbar.addAction("Actualizar", browser.reload)
        window.setCentralWidget(browser)
        browser.setUrl(QUrl(f"http://127.0.0.1:{server.server_port}/login"))
        window.show()
        qt_app.exec()
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)


if __name__ == "__main__":
    main()
