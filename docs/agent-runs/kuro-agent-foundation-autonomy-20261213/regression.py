"""Run selected desktop cases with disposable memory, cwd and speech logs."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
LLM = ROOT / "Open-LLM-VTuber"


def main():
    sys.path[:0] = [str(p) for p in (ROOT / "tests", LLM / "tests", ROOT, LLM / "src", LLM, LLM / "local_mcp")]
    os.environ["PYTHONPATH"] = os.pathsep.join(sys.path[:6])
    for key in list(os.environ):
        if key.startswith("KURO_"):
            del os.environ[key]
    if "--native-review" in sys.argv:
        sys.argv.remove("--native-review")
        os.environ["KURO_TEST_NATIVE_REVIEW"] = "1"
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="desktop-regression-") as temp:
        try:
            os.chdir(temp)
            os.environ["KURO_MEMORY_ROOT"] = str(Path(temp) / "memory")
            # A QCoreApplication created by a transport fixture cannot be
            # upgraded to QApplication when a later test needs widgets.
            if any(name.startswith("test_qt_") for name in sys.argv[1:]):
                from PySide6.QtWidgets import QApplication
                app = QApplication.instance() or QApplication([])
                assert isinstance(app, QApplication)
            from loguru import logger
            logger.remove()
            # The pre-Speech-V3 Git tree has no rejection ledger. Also run
            # task-only changes on that tree without importing local WIP.
            if (LLM / "src/open_llm_vtuber/conversations/speech_failure_log.py").is_file():
                from open_llm_vtuber.conversations import speech_failure_log
                speech_failure_log._LOG_PATH = Path(temp) / "rejections.jsonl"
            tests = unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:] or ["test_desktop_agents"])
            result = unittest.TextTestRunner().run(tests)
            return int(not result.wasSuccessful() or bool(result.skipped))
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    raise SystemExit(main())
