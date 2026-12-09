"""Opt-in native Qt approval with a disposable policy and real read-only stdio clock."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch
from types import SimpleNamespace

from kuro_launcher.tool_review import ToolReviews, decide, launcher_verifier, VERIFY_ENV
from kuro_launcher.tool_policy_settings import ToolPolicySettings
from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection

RT = Path(__file__).resolve().parents[1] / "Open-LLM-VTuber"
NAME = "kuro-web::get_current_time"


@unittest.skipUnless(
    os.getenv("KURO_TEST_NATIVE_REVIEW") == "1", "requires local Qt and configured stdio clock"
)
class NativeReview(unittest.IsolatedAsyncioTestCase):
    async def test_native_approval_cancel_duplicate_and_adoption(self):
        from PySide6.QtWidgets import QApplication, QMessageBox
        from PySide6.QtCore import QTimer
        from kuro_launcher.qt_web_host import confirm_tool_operation

        app = QApplication.instance() or QApplication([])
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(RT)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "tool_policy.json"
            path.write_text(
                json.dumps(
                    {"default_mode": "blocked", "tools": {NAME: {"mode": "confirm", "enabled": True}}}
                ),
                encoding="utf8",
            )
            with patch.dict(
                os.environ, {VERIFY_ENV: launcher_verifier(), "KURO_TOOL_POLICY_PATH": str(path)}
            ):
                registry = ServerRegistry(RT / "mcp_servers.json")
                adapter = ToolAdapter(registry)
                _, o, c = await adapter.get_tools(["kuro-web"])
                manager = ToolManager(o, c, adapter.get_last_formatted_tools_dict())
                manager.bind_discovery(adapter, ["kuro-web"])
                client = MCPClient(registry)
                executor = ToolExecutor(client, manager)
                scope = dict(client_uid="test", context_id="test", conf_uid="test", history_uid="test")
                decisions = []
                chat = SimpleNamespace(_conversation_identity=lambda: scope, _send_json=decisions.append)

                async def send(raw):
                    request = json.loads(raw)

                    def confirm(method, review):
                        self.assertEqual(review["tool"], NAME)

                        def click():
                            dialog = app.activeModalWidget()
                            dialog.button(button).click()

                        QTimer.singleShot(0, click)
                        return confirm_tool_operation(None, review)

                    decide(chat, request, confirm)
                    signed = decisions[-1]
                    self.assertIsNone(executor.reviews.resolve(dict(signed, accepted=not signed["accepted"])))
                    executor.reviews.resolve(signed)

                identity = lambda: scope
                selection = ToolSelection(manager, "OpenAI")

                async def run():
                    events = [
                        x
                        async for x in executor.execute_tools(
                            [dict(id="clock", name=NAME, input={})], "OpenAI", selection
                        )
                    ]
                    return events[-2]

                store = ToolPolicySettings(path)
                async with executor.turn_session(), patch_context(client) as wire:
                    await selection.discover({"load": [NAME]}, executor._tool_policy)
                    from open_llm_vtuber.mcpp.tool_result import failure_notice

                    executor.reviews = ToolReviews.paired(None, "reattached", identity, send)
                    unavailable = await run()
                    self.assertEqual(unavailable["reason_code"], "confirmation_unavailable")
                    self.assertIn("未送出", failure_notice(unavailable))
                    self.assertFalse(executor.inventory()["confirmation_available"])
                    self.assertEqual(wire.await_count, 0)
                    executor.reviews = ToolReviews.paired(None, launcher_verifier(), identity, send)
                    self.assertTrue(executor.inventory()["confirmation_available"])
                    button = QMessageBox.StandardButton.No
                    self.assertEqual((await run())["reason_code"], "confirmation_cancelled")
                    self.assertEqual(wire.await_count, 0)
                    button = QMessageBox.StandardButton.Yes
                    self.assertEqual((await run())["outcome"], "actual_success")
                    self.assertEqual(executor.reviews.resolve(decisions[-1])["outcome"], "actual_success")
                    self.assertEqual(wire.await_count, 1)
                    for enabled in (False, True):
                        saved = store.update(
                            dict(name=NAME, enabled=enabled, expectedDigest=store.read()["digest"]),
                            confirmed=True,
                            inventory=executor.inventory(),
                        )
                        self.assertEqual(saved["digest"], executor.inventory()["policy_digest"])
                        result = await run()
                        self.assertEqual(result["status"], "completed" if enabled else "blocked")
                    self.assertEqual(wire.await_count, 2)


@asynccontextmanager
async def patch_context(client):
    with patch.object(client, "call_tool", wraps=client.call_tool) as wire:
        yield wire


class Pairing(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_settles_pending(self):
        import asyncio

        sent = asyncio.Event()

        async def send(raw):
            sent.set()

        with patch.dict(os.environ, {VERIFY_ENV: launcher_verifier()}):
            identity = lambda: {"client_uid": "isolated"}
            reviews = ToolReviews.paired(None, launcher_verifier(), identity, send)
            pending = asyncio.create_task(reviews.request(NAME, {}, {}, "policy", "schema", "call"))
            await sent.wait()
            self.assertIsNone(ToolReviews.paired(reviews, "other", identity, send))
            _, status = await asyncio.wait_for(pending, 1)
            self.assertEqual(status, "confirmation_unavailable")
            self.assertFalse(reviews.pending)


@unittest.skipUnless(os.getenv("KURO_TEST_NATIVE_REVIEW") == "1", "requires configured local stdio tools")
class ReadOnlyRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_real_descriptors_and_clock_after_timeout(self):
        from open_llm_vtuber.mcpp.mcp_client import ValidatedClientSession

        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(RT)
        registry = ServerRegistry(RT / "mcp_servers.json")
        adapter = ToolAdapter(registry)
        names = ["kuro-web", "kuro-mail", "kuro-filesystem"]
        _, o, c = await adapter.get_tools(names)
        manager = ToolManager(o, c, adapter.get_last_formatted_tools_dict())
        manager.bind_discovery(adapter, names)
        executor = ToolExecutor(MCPClient(registry), manager)

        async def turn():
            async with executor.turn_session():
                selection = ToolSelection(manager, "OpenAI")
                await selection.discover({"load": [NAME]}, executor._tool_policy)
                events = [
                    x
                    async for x in executor.execute_tools(
                        [dict(id="clock", name=NAME, input={})], "OpenAI", selection
                    )
                ]
                return events[-2]

        with patch.object(ValidatedClientSession, "call_tool", side_effect=TimeoutError()):
            first = await turn()
        self.assertEqual(first["reason_code"], "timeout")
        self.assertTrue(first["may_have_executed"])
        self.assertEqual((await turn())["outcome"], "actual_success")
        for name in (
            "kuro-mail::mail.search_recent",
            "kuro-mail::mail.list_unread",
            "kuro-web::search_web",
            "kuro-web::fetch_content",
            NAME,
            "kuro-filesystem::search_past_conversations",
        ):
            self.assertTrue(manager.get_tool(name).read_only, name)
        for name in ("mail.refresh", "mail.auth_start", "mail.auth_finish"):
            self.assertFalse(manager.get_tool("kuro-mail::" + name).read_only)
