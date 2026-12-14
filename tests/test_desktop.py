import sys
import types
import unittest
from unittest.mock import Mock, patch

from src.desktop import main


class DesktopLauncherTests(unittest.TestCase):
    def _run_launcher(self, supplied_app=None, run_error=None):
        qt_app = Mock()
        qt_app.exec.side_effect = run_error
        server = Mock(server_port=43127)
        server_thread = Mock()
        window = Mock()
        toolbar = Mock()
        browser = Mock()
        modules = {
            "PySide6": types.ModuleType("PySide6"),
            "PySide6.QtCore": types.ModuleType("PySide6.QtCore"),
            "PySide6.QtGui": types.ModuleType("PySide6.QtGui"),
            "PySide6.QtWidgets": types.ModuleType("PySide6.QtWidgets"),
            "PySide6.QtWebEngineWidgets": types.ModuleType("PySide6.QtWebEngineWidgets"),
        }
        modules["PySide6.QtCore"].QUrl = Mock(side_effect=lambda value: value)
        modules["PySide6.QtGui"].QIcon = Mock()
        modules["PySide6.QtWidgets"].QApplication = Mock()
        modules["PySide6.QtWidgets"].QApplication.instance.return_value = qt_app
        modules["PySide6.QtWidgets"].QMainWindow = Mock(return_value=window)
        modules["PySide6.QtWidgets"].QToolBar = Mock(return_value=toolbar)
        modules["PySide6.QtWebEngineWidgets"].QWebEngineView = Mock(return_value=browser)
        app = object() if supplied_app is None else supplied_app
        fake_main = types.ModuleType("src.main")
        fake_main.app = app

        with (
            patch.dict(sys.modules, {**modules, "src.main": fake_main}),
            patch("src.desktop._ensure_initial_admin", return_value=True),
            patch("src.desktop.make_server", return_value=server) as make_server,
            patch("src.desktop.Thread", return_value=server_thread) as thread,
        ):
            try:
                main(supplied_app)
            finally:
                make_server.assert_called_once_with("127.0.0.1", 0, app, threaded=True)
                thread.assert_called_once()
                server_thread.start.assert_called_once_with()
                server.shutdown.assert_called_once_with()
                server.server_close.assert_called_once_with()
                server_thread.join.assert_called_once_with(timeout=5)

        browser.setUrl.assert_called_once_with("http://127.0.0.1:43127/login")
        window.setCentralWidget.assert_called_once_with(browser)
        window.show.assert_called_once_with()
        return qt_app

    def test_opens_app_in_native_qt_window(self):
        self._run_launcher()

    def test_uses_supplied_flask_app_for_desktop_server(self):
        self._run_launcher(supplied_app=object())

    def test_stops_local_server_if_window_event_loop_fails(self):
        with self.assertRaisesRegex(RuntimeError, "Qt failed"):
            self._run_launcher(run_error=RuntimeError("Qt failed"))


if __name__ == "__main__":
    unittest.main()
