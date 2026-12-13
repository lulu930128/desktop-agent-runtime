"""Run the foundation regression selection in a disposable cwd, without live services."""
from pathlib import Path
import os
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
CASES = (
    "test_foundation_core",
    "test_schedule_core",
    "test_schedule_notifications",
    "test_kuro_core_api_host",
    "test_kuro_core_work_g2",
    "test_g2_mail_failure",
    "test_g2_source_overview",
    "test_g2_integration_boundaries",
    "test_g2_transport_budget",
    "test_unified_calendar.Unified.test_mapped_notification_and_completion",
    "test_unified_calendar.Unified.test_snooze_takeover_and_rollback",
    "test_calendar_core.CalendarTests.test_reminder_survives_refresh",
    "test_foundation_memory",
    "test_personal_experience",
    "test_mcp_m0_memory",
    "test_companion_memory",
    "test_k01_receipts",
    "test_persona_profile",
    "test_experience_time",
    "test_mail_status_handoff",
    "test_mail_work_handoff",
    "test_g2_tool_settings",
    "test_r4_history_transport",
)


def main():
    sys.dont_write_bytecode = True
    sys.path[:0] = [
        str(ROOT / "tests"),
        str(ROOT / "Open-LLM-VTuber/local_mcp"),
        str(ROOT / "Open-LLM-VTuber/tests"),
        str(ROOT),
        str(ROOT / "Open-LLM-VTuber/src"),
        str(ROOT / "Open-LLM-VTuber"),
    ]
    for key in list(os.environ):
        if key.startswith("KURO_"):
            del os.environ[key]
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from loguru import logger
    logger.remove()
    previous = Path.cwd()
    with tempfile.TemporaryDirectory(prefix="kuro-foundation-") as tmp:
        os.environ["KURO_MEMORY_ROOT"] = str(Path(tmp) / "memories")
        try:
            os.chdir(tmp)
            suite = unittest.defaultTestLoader.loadTestsFromNames(CASES)
            result = unittest.TextTestRunner().run(suite)
            return int(not result.wasSuccessful() or bool(result.skipped))
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    raise SystemExit(main())
