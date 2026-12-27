from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import launcher_qt


def activate_window(window):
    """Anonymous auto-reset event. Never signal the user's running instance."""
    import win32event
    from PySide6.QtCore import QEventLoop, QTimer
    handle = win32event.CreateEvent(None, False, True, None)
    with patch.object(launcher_qt, "_qt_activate_event_handle", int(handle)):
        listener = launcher_qt._start_activation_timer(window)
        loop = QEventLoop()
        listener.activated.connect(loop.quit)
        QTimer.singleShot(1500, loop.quit)
        try:
            loop.exec()
        finally:
            listener.stop()


class LauncherEntrypointTests(unittest.TestCase):
    def test_desktop_vbs_targets_qt_without_work_panel_build(self):
        script = (Path(__file__).resolve().parents[1] / '桌寵啟動器.vbs').read_text(encoding='ascii')
        self.assertNotIn('work-panel.html', script)
        self.assertNotIn('workPanelEntry', script)
        self.assertIn('launcherArgs = """" & launcherScript & """"', script)
        self.assertIn('WScript.Arguments.Named.Exists("check")', script)
        self.assertNotIn('--work-panel', script)
        self.assertNotIn('cmd = "pyw ', script)

    def test_repeated_launch_signals_primary_qt(self):
        with patch.object(launcher_qt, '_signal_existing_qt', return_value=True) as signal:
            self.assertTrue(launcher_qt._activate_existing_launcher())
        signal.assert_called_once_with()

    def test_second_launch_does_not_rebuild_owner(self):
        with patch.object(launcher_qt, "_acquire_launcher_instance", return_value=False), \
             patch.object(launcher_qt, "_load_env") as load, \
             patch.object(launcher_qt, "_create_qt_activation_event") as create, \
             patch.object(launcher_qt, "_activate_existing_launcher", side_effect=[True,False]) as signal:
            self.assertEqual(launcher_qt.main(), 0)
            self.assertEqual(launcher_qt.main(), 3)
            self.assertEqual(signal.call_count, 2)
            create.assert_not_called()
            load.assert_not_called()

    def test_failed_activation_reports_failure(self):
        with patch.object(launcher_qt, '_signal_existing_qt', return_value=False) as signal:
            self.assertFalse(launcher_qt._activate_existing_launcher())
        signal.assert_called_once_with()

    def test_activation_event_targets_qt_and_entrypoint_has_no_listener(self):
        self.assertEqual(launcher_qt.WINDOWS_QT_ACTIVATE_EVENT_NAME,
                         'Local\\KuroDesktopAgentQtActivate')
        source = Path(launcher_qt.__file__).read_text(encoding='utf-8')
        for legacy in ('WorkPanelControlServer', '23568', 'request_work_panel_activation',
                       'work_panel_api', 'WorkPanelActivate'):
            self.assertNotIn(legacy, source)

    def test_first_launch_visible_with_auto_start(self):
        self.check_first_launch(True)

    def test_first_launch_visible_without_auto_start(self):
        self.check_first_launch(False)


    def test_invalid_pin_stops_before_application_or_owner(self):
        cfg = SimpleNamespace(root=Path.cwd(), logs_dir=Path.cwd() / 'unused-test-log')
        with patch.object(launcher_qt, '_load_env'), \
             patch.object(launcher_qt, '_set_windows_app_user_model_id'), \
             patch.object(launcher_qt, '_acquire_launcher_instance', return_value=True), \
             patch.object(launcher_qt, '_create_qt_activation_event'), \
             patch.object(launcher_qt, '_close_launcher_activation_event') as close, \
             patch('kuro_launcher.config.load_config', return_value=cfg), \
             patch('kuro_launcher.utils.build_logs_dir', return_value=cfg.logs_dir), \
             patch('kuro_launcher.runtime_logging.setup_runtime_logging'), \
             patch('kuro_launcher.qt_web_release.prepare_owner_presentation', side_effect=ValueError('tampered')), \
             patch('PySide6.QtWidgets.QApplication') as app, \
             patch('kuro_launcher.qt_app.KuroQtLauncherWindow') as window:
            self.assertEqual(launcher_qt.main(), 2)
        app.assert_not_called()
        window.assert_not_called()
        close.assert_called_once_with()

    def check_first_launch(self, auto_start):
        from PySide6.QtCore import QCoreApplication
        # Scheme registration must precede the first Qt application. A suite
        # may already own one, so run the same case with a fresh Qt process.
        if QCoreApplication.instance() is not None:
            self.assertNotEqual(__name__, "__main__", "Child already has a Qt application")
            script = Path(__file__).resolve()
            paths = [str(script.parents[1]), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
            case = f"{type(self).__name__}.{self._testMethodName}"
            child = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(script), case],
                env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths)),
                capture_output=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(child.returncode, 0, child.stdout + child.stderr)
            self.assertIn("Ran 1 test", child.stderr)
            self.assertNotIn("skipped=", child.stderr)
            return

        cfg = SimpleNamespace(root=Path.cwd(), logs_dir=Path.cwd() / 'launcher_logs',
                              startup_auto_start=auto_start)
        app = Mock()
        app.exec.return_value = 0
        with patch.object(launcher_qt, '_load_env'), \
             patch.object(launcher_qt, '_set_windows_app_user_model_id'), \
             patch.object(launcher_qt, '_acquire_launcher_instance', return_value=True), \
             patch.object(launcher_qt, '_create_qt_activation_event'), \
             patch('kuro_launcher.config.load_config', return_value=cfg), \
             patch('kuro_launcher.utils.build_logs_dir', return_value=cfg.logs_dir), \
             patch('kuro_launcher.runtime_logging.setup_runtime_logging'), \
             patch('PySide6.QtWidgets.QApplication', return_value=app), \
             patch.object(launcher_qt, '_start_activation_timer') as activation, \
             patch('kuro_launcher.qt_app.KuroQtLauncherWindow') as window:
            self.assertEqual(launcher_qt.main(), 0)
            window.return_value.reveal.assert_called_once_with()
            activation.assert_called_once_with(window.return_value)
        from kuro_launcher.qt_web_release import RELEASE_PIN, VerifiedOwnerBundle
        window.assert_called_once()
        self.assertEqual(window.call_args.args, (cfg,))
        bundle = window.call_args.kwargs['web_bundle']
        self.assertIsInstance(bundle, VerifiedOwnerBundle)
        self.assertEqual(bundle.pin, RELEASE_PIN)
        self.assertIn('/work-panel.html', bundle.assets)
        window.return_value.hide.assert_not_called()
        app.setQuitOnLastWindowClosed.assert_called_once_with(False)


if __name__ == '__main__':
    unittest.main()
