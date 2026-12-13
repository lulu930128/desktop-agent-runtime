"""Synthetic diagnostic boundary tests. Do not use real secrets or real log files."""
import io
import unittest
from unittest.mock import AsyncMock, patch

from loguru import logger

from kuro_launcher.diagnostics import diagnostic_line, protect_log_record
from kuro_launcher.procs import _pump_stream


class DiagnosticTests(unittest.IsolatedAsyncioTestCase):
    def test_sanitize_both_launcher_sinks(self):
        marker = "example-do-not-keep"
        data = [
            f"sk-proj-{marker}", f"Authorization: Bearer {marker}",
            f"OPENAI_API_KEY={marker}", f'{{"agent_config": {{"key": "{marker}"}}}}',
            f"Access_Token={marker}", f"https://localhost/?code={marker}",
            f"'api_key': '{marker}'", f"client_secret: {marker}",
            f"input_value={marker}", f"KURO_CORE_TOKEN={marker}",
            f"Authorization: Basic {marker}", f"Cookie: {marker}",
        ]
        for line in data:
            self.assertNotIn(marker, diagnostic_line(line))
        good = 'speech_timing {"request_id":"A","input_tokens":15,"error":"invalid_anchor"}'
        raw = io.StringIO("\n".join([*data, good]) + "\n")
        out, combined = io.StringIO(), io.StringIO()
        _pump_stream(raw, out, combined, "STDERR")
        for channel in (out, combined):
            self.assertNotIn(marker, channel.getvalue())
            self.assertIn(good, channel.getvalue())

    def test_logger_keeps_class_and_location_without_local_or_exception_values(self):
        isolated = logger.patch(protect_log_record)
        output = io.StringIO()
        sink = isolated.add(output, format="{message} | {extra}", diagnose=False)
        self.addCleanup(isolated.remove, sink)
        marker = "example-never-log"
        isolated.bind(client=marker).debug("llm_usage input_tokens=20")
        isolated.debug("Loaded agent_config={{'private': '{}'}}", marker)
        try:
            raise ValueError(marker)
        except ValueError:
            isolated.exception("provider initialization failed")
        result = output.getvalue()
        self.assertIn("llm_usage input_tokens=20", result)
        self.assertIn("provider initialization failed", result)
        self.assertIn("ValueError test_logger_keeps_class", result)
        self.assertNotIn(marker, result)

    async def test_bridge_omits_provider_body_in_error_result_and_log(self):
        from bridges import deeplx_bridge as bridge

        marker = "simulated-private-provider-body"
        with (
            patch.object(bridge, "last", {"text": "", "ts": 0, "data": ""}),
            patch.object(bridge, "ENABLE_OLLAMA_FALLBACK", False),
            patch.object(bridge, "ENABLE_DEEPLX_FALLBACK", False),
            patch.object(bridge, "translate_openai_to_ja", AsyncMock(side_effect=RuntimeError(marker))),
            self.assertLogs(bridge.logger, level="DEBUG") as log,
        ):
            result = await bridge._translate_impl({"text": "test"})
        self.assertNotIn(marker, str(result))
        self.assertNotIn(marker, str(log.output))
        self.assertEqual(result["errors"]["openai"], "RuntimeError")
        self.assertEqual(bridge._failure_reason(bridge.BridgeFailure("OpenAI HTTP 429")), "OpenAI HTTP 429")
