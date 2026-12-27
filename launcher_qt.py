import datetime
import os
import sys
import time
from pathlib import Path


def _bootstrap_base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        base_dir = Path(getattr(sys, "_MEIPASS")).resolve()
    else:
        base_dir = Path(__file__).parent.resolve()

    if str(base_dir) not in sys.path:
        sys.path.insert(0, str(base_dir))
    return base_dir


BASE_DIR = _bootstrap_base_dir()
OPEN_LLM_SRC = BASE_DIR / "Open-LLM-VTuber" / "src"
if str(OPEN_LLM_SRC.parent) not in sys.path:
    sys.path.append(str(OPEN_LLM_SRC.parent))  # Shared legacy prompts loader.
if OPEN_LLM_SRC.exists() and str(OPEN_LLM_SRC) not in sys.path:
    sys.path.insert(0, str(OPEN_LLM_SRC))

WINDOWS_APP_USER_MODEL_ID = "kuro.desktop-agent"
WINDOWS_INSTANCE_MUTEX_NAME = "Local\\KuroDesktopAgentLauncher"
WINDOWS_QT_ACTIVATE_EVENT_NAME = "Local\\KuroDesktopAgentQtActivate"
WINDOWS_ERROR_ALREADY_EXISTS = 183
WINDOWS_EVENT_MODIFY_STATE = 0x0002
_instance_mutex_handle = None
_qt_activate_event_handle = None


def _acquire_launcher_instance() -> bool:
    global _instance_mutex_handle
    if os.name != "nt":
        return True

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateMutexW(None, False, WINDOWS_INSTANCE_MUTEX_NAME)
    if not handle:
        print("[launcher-qt][WARN] unable to create the launcher instance mutex.", flush=True)
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == WINDOWS_ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False

    _instance_mutex_handle = handle
    return True


def _create_qt_activation_event() -> bool:
    global _qt_activate_event_handle
    if os.name != "nt":
        return False

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = (
        wintypes.LPVOID,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    )
    kernel32.CreateEventW.restype = wintypes.HANDLE

    handle = kernel32.CreateEventW(
        None,
        False,
        False,
        WINDOWS_QT_ACTIVATE_EVENT_NAME,
    )
    if not handle:
        print("[launcher-qt][WARN] unable to create the Qt activation event.", flush=True)
        return False
    _qt_activate_event_handle = handle
    return True


def _signal_activation_event(event_name: str, label: str) -> bool:
    if os.name != "nt":
        return False

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = (wintypes.HANDLE,)
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    for attempt in range(20):
        handle = kernel32.OpenEventW(
            WINDOWS_EVENT_MODIFY_STATE,
            False,
            event_name,
        )
        if handle:
            try:
                if not kernel32.SetEvent(handle):
                    print(f"[launcher-qt][WARN] unable to signal {label}.", flush=True)
                    return False
            finally:
                kernel32.CloseHandle(handle)
            print(f"[launcher-qt] {label} requested.", flush=True)
            return True
        if attempt < 19:
            time.sleep(0.1)

    print(f"[launcher-qt][WARN] {label} event is unavailable.", flush=True)
    return False


def _signal_existing_qt() -> bool:
    return _signal_activation_event(
        WINDOWS_QT_ACTIVATE_EVENT_NAME,
        "existing Qt activation",
    )


def _close_launcher_activation_event() -> None:
    global _qt_activate_event_handle
    handles = (_qt_activate_event_handle,)
    _qt_activate_event_handle = None
    if os.name != "nt":
        return

    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    for handle in handles:
        if handle:
            kernel32.CloseHandle(handle)


def _activate_existing_launcher() -> bool:
    # The primary Qt instance owns application activation.
    return _signal_existing_qt()


def _start_activation_timer(window):
    """Keep the native fixture's stop/isActive contract without polling."""
    if os.name != "nt" or not _qt_activate_event_handle:
        return None
    from PySide6.QtCore import QWinEventNotifier, Slot
    from shiboken6 import VoidPtr

    class Activation(QWinEventNotifier):
        # The auto-reset event is already consumed by Qt's Windows wait.
        # A Qt slot avoids converting the native HANDLE into a Python argument.
        @Slot()
        def reveal_requested(self):
            if not self.isEnabled():
                return
            print("[launcher-qt] Qt activation signal received.", flush=True)
            window.reveal()

        def stop(self):
            self.setEnabled(False)

        def isActive(self):
            return self.isEnabled()

    notifier = Activation(VoidPtr(_qt_activate_event_handle), window)
    notifier.activated.connect(notifier.reveal_requested)
    window.activation_timer = notifier
    return notifier


def _set_windows_app_user_model_id() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            WINDOWS_APP_USER_MODEL_ID
        )
    except Exception:
        pass


def _load_env() -> None:
    from kuro_launcher.utils import load_env_file

    for env_path in (BASE_DIR / ".env", BASE_DIR / ".env.local"):
        try:
            loaded = load_env_file(env_path, override=True)
            if loaded:
                print(f"[launcher-qt] env  : loaded {env_path.name} ({loaded} vars)")
        except Exception as exc:
            print(f"[launcher-qt][WARN] failed to load {env_path.name}: {exc}")

    if os.environ.get("OPENAI_LLM_API_KEY") and not os.environ.get("OPENAI_API_KEY"):
        os.environ["OPENAI_API_KEY"] = os.environ["OPENAI_LLM_API_KEY"]
    if os.environ.get("OPENAI_API_KEY") and not os.environ.get("OPENAI_LLM_API_KEY"):
        os.environ["OPENAI_LLM_API_KEY"] = os.environ["OPENAI_API_KEY"]


def main() -> int:
    if not _acquire_launcher_instance():
        print("[launcher-qt] an existing launcher instance is already running.", flush=True)
        return 0 if _activate_existing_launcher() else 3

    # Make a concurrent second launch observable during slow imports. The
    # auto-reset handle retains the request until the native notifier attaches.
    _create_qt_activation_event()
    try:
        return _run_owner()
    finally:
        _close_launcher_activation_event()


def _run_owner() -> int:
    _set_windows_app_user_model_id()
    _load_env()
    from kuro_launcher.services import claim_experience_handoff
    claim_experience_handoff()

    cfg_path = BASE_DIR / "kuro_launcher.settings.yaml"
    print(f"[launcher-qt] start: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"[launcher-qt] cwd  : {Path.cwd()}")
    print(f"[launcher-qt] here : {BASE_DIR}")
    print(f"[launcher-qt] cfg  : {cfg_path}")

    if not cfg_path.exists():
        print(f"[launcher-qt][ERROR] missing config: {cfg_path}")
        return 2

    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except ImportError as exc:
        print("[launcher-qt][ERROR] PySide6 is not installed in this environment.")
        print("[launcher-qt] install example: python -m pip install -r requirements-qt.txt")
        print(f"[launcher-qt] import error: {exc}")
        return 2

    from kuro_launcher.config import load_config
    from kuro_launcher.qt_app import KuroQtLauncherWindow
    from kuro_launcher.runtime_logging import setup_runtime_logging
    from kuro_launcher.utils import build_logs_dir

    cfg = load_config(cfg_path)
    log_dir = build_logs_dir(cfg.logs_dir, "launcher-qt", run_id=None, aggregate_daily=True)
    log_path = setup_runtime_logging(log_dir)
    print(f"[launcher-qt] log  : {log_path or 'no captured output'}")
    print(f"[launcher-qt] root : {cfg.root}")

    from kuro_launcher.qt_web_release import prepare_owner_presentation
    # The signed Git Web bundle is the only desktop presentation. Validate it
    # before QApplication; failure must never construct a fallback window.
    try:
        web_bundle = prepare_owner_presentation(BASE_DIR)
        print(f"[launcher-qt] verified presentation pid={os.getpid()} bundle={web_bundle.pin.fingerprint}", flush=True)
    except Exception as exc:
        print(f"[launcher-qt][ERROR] Web assets unavailable: {type(exc).__name__}", flush=True)
        return 2
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Kuro")
    app.setApplicationDisplayName("Kuro")
    app.setOrganizationName("Kuro")

    try:
        print("[launcher-qt] window: constructing", flush=True)
        window = KuroQtLauncherWindow(
            cfg,
            web_bundle=web_bundle,
        )
        print("[launcher-qt] window: constructed", flush=True)
    except Exception as exc:
        print(f"[launcher-qt][ERROR] window construction failed: {exc}", flush=True)
        QMessageBox.critical(None, "Kuro", f"啟動 Qt 視窗失敗：\n{exc}")
        return 1

    if _instance_mutex_handle:
        from kuro_launcher.qt_control import DesktopControl
        window.desktop_control = DesktopControl(window)
    _start_activation_timer(window)

    app.aboutToQuit.connect(window.cleanup)

    window.reveal()
    print(
        f"[launcher-qt] window: shown visible={window.isVisible()} minimized={window.isMinimized()}",
        flush=True,
    )
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
