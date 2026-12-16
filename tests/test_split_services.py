"""Runtime-only integration tests. Enable installed stdio owners with KURO_TEST_SPLIT_STDIO=1."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from calendar_fixture import Fixture
from kuro_launcher import split_services as split
from kuro_launcher.mail_poller_runtime import MailPollerRuntime
from kuro_launcher.runtime_conf import build_runtime_conf
from kuro_launcher.runtime_revision import inventory
from open_llm_vtuber.mcpp import read_jobs, server_registry
from open_llm_vtuber.mcpp.mcp_client import MCPClient, stdio_environment
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy

ROOT = split.ROOT
EXPECTED = {
    "kuro-web": "get_current_time search_web smart_search_web advanced_search_web fetch_content",
    "kuro-mail": ("mail.auth_status mail.auth_start mail.auth_finish mail.list_unread mail.search_recent "
                  "mail.get_message_summary mail.get_message_detail mail.daily_brief mail.refresh"),
    "kuro-schedule": ("schedule_status schedule_list google_event calendar_receipt calendar_withdraw "
                      "google_write local_schedule_write"),
    **split.PARSERS,
}


def registry_fixture(test, root):
    llm = root / "Open-LLM-VTuber"
    llm.mkdir()
    entry = llm / "local_mcp/schedule_tools_server.py"
    patched = patch.object(server_registry, "SCHEDULE_ENTRY", entry)
    patched.start()
    test.addCleanup(patched.stop)
    path = llm / "mcp_servers.json"
    owners = {
        key: {"command": sys.executable, "args": [str(entry.parent / (name + ".py"))]}
        for key, name in [("kuro-web", "web_tools_server"), ("kuro-mail", "mail_tools_server"),
                          ("kuro-filesystem", "filesystem_tools_server")]
    }
    path.write_text(json.dumps({"mcp_servers": owners}), encoding="utf-8")
    return path


class ReadJobTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_changed_and_malformed_receipts_stop(self):
        from unittest.mock import AsyncMock
        from open_llm_vtuber.mcpp.tool_result import ToolResult

        args = {"path": "fixture", "wait_seconds": 0}
        schema = {"properties": {"wait_seconds": {"default": 8}}}
        pending = ToolResult(structured_content={"ok": True, "complete": False, "status": "in_progress", "job_id": "first"})
        bad = replace(pending, structured_content={**pending.structured_content, "job_id": ""})
        call = AsyncMock()
        self.assertEqual((await read_jobs.finish_read(read_jobs.MEDIA, bad, args, schema, call)).reason_code, "invalid_job_receipt")
        call.assert_not_awaited()
        for result in (ToolResult(is_error=True, status="failed", owner_code="JOB_UNKNOWN_OR_CHANGED"),
                       replace(pending, structured_content={**pending.structured_content, "job_id": "second"})):
            call = AsyncMock(return_value=result)
            final = await read_jobs.finish_read(read_jobs.MEDIA, pending, args, schema, call)
            self.assertTrue(final.is_error)
            call.assert_awaited_once_with({**args, "job_id": "first", "wait_seconds": 8})

    async def test_cancel_during_repeated_early_pending_does_not_resubmit(self):
        from open_llm_vtuber.mcpp.tool_result import ToolResult
        pending = ToolResult(structured_content={"ok": True, "complete": False, "status": "in_progress", "job_id": "x"})
        first_poll = asyncio.Event()
        calls = []

        async def call(args):
            calls.append(args)
            first_poll.set()
            return pending

        task = asyncio.create_task(read_jobs.finish_read(read_jobs.MEDIA, pending, {"path": "fixture"},
                                       {"properties": {"wait_seconds": {"default": 8}}}, call))
        await asyncio.wait_for(first_poll.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(calls, [{"path": "fixture", "job_id": "x", "wait_seconds": 8}])


class SelectionTests(unittest.TestCase):
    def test_atomic_adoption_and_rollback_without_registry_or_history_changes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {split.MODE_ENV: ""}):
            root = Path(tmp)
            path = registry_fixture(self, root)
            original = path.read_bytes()
            with patch.object(split, "SERVICE_ROOT", root / "owners"):
                legacy = server_registry.ServerRegistry(path)
                legacy_stamps = inventory(root, ("tools", "mail"))
                with self.assertRaisesRegex(ValueError, "Missing service entries"):
                    split.select(root, "split")
                self.assertEqual(split.mode(root), "legacy")
                for name in split.missing_entries():
                    item = Path(name)
                    item.parent.mkdir(parents=True, exist_ok=True)
                    item.write_bytes(b"fixture")
                split.select(root, "split")
                adopted = server_registry.ServerRegistry(path)
                self.assertEqual(set(adopted.servers) - set(legacy.servers), set(split.PARSERS))
                self.assertEqual(adopted.get_server("kuro-filesystem"), legacy.get_server("kuro-filesystem"))
                self.assertEqual(path.read_bytes(), original)
                for name in split.PROJECTS:
                    python, entry = split.command(name)
                    self.assertEqual((adopted.servers[name].command, adopted.servers[name].args[-1]), (python, entry))
                schedule = adopted.servers["kuro-schedule"]
                for forged in (replace(schedule, args=["other.py"]), replace(schedule, env={"X": "1"}),
                               replace(schedule, command=sys.executable), replace(schedule, cwd=str(root))):
                    with self.assertRaisesRegex(ValueError, "invalid_core_consumer"):
                        stdio_environment(adopted, forged)
                for name in split.PARSERS:
                    owner = adopted.servers[name]
                    self.assertEqual(owner.env, {"MCP_PARSER_ROOTS": str(Path(owner.args[-1]).parent / "inbox")})
                    self.assertTrue(owner.require_read_only)
                    if name == "document-parser":
                        self.assertGreater(owner.call_timeout.total_seconds(), 600)
                    else:
                        self.assertGreater(owner.timeout.total_seconds(), 15)
                self.assertEqual(inventory(root, ("tools", "mail"), mcp_mode="legacy"), legacy_stamps)
                before = inventory(root, ("tools", "mail"))
                self.assertTrue(all(before.values()))
                Path(split.command("kuro-mail", "mail_poller.py")[1]).write_bytes(b"changed")
                after = inventory(root, ("tools", "mail"))
                self.assertTrue(all(after[k] != before[k] for k in after))
                Path(split.command("document-parser")[1]).unlink()
                self.assertIsNone(inventory(root, ("tools",))["tools"])
                self.assertEqual(server_registry.ServerRegistry(path).get_server("document-parser").command,
                                 split.command("document-parser")[0])
                split.select(root, "legacy")
                self.assertEqual(server_registry.ServerRegistry(path).servers, legacy.servers)
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(split.role_servers("other", ["kuro-web"], "split"), ["kuro-web"])
                self.assertEqual(split.role_servers("kuro_01", [], "split"), [])


@unittest.skipUnless(os.environ.get("KURO_TEST_SPLIT_STDIO") == "1", "opt-in installed stdio owners")
class InstalledServices(Fixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.root = self.path.parent
        self.llm = self.root / "Open-LLM-VTuber"
        self.registry = registry_fixture(self, self.root)
        self.private = self.root / "fixture-mail"
        self.private.mkdir()
        env = {
            split.MODE_ENV: "", "KURO_GMAIL_PRIVATE_DIR": str(self.private), "KURO_MAIL_BRIEFING_AUTO": "0",
            "KURO_CORE_URL": self.url, "KURO_CORE_TOKEN": "s" * 40, "KURO_CORE_INSTANCE": "test",
            "KURO_TOOL_POLICY_PATH": str(ROOT / "Open-LLM-VTuber/tool_policy.json"),
        }
        isolate = patch.dict(os.environ, env)
        isolate.start()
        self.addCleanup(isolate.stop)
        for key in list(os.environ):
            if key.startswith(("KURO_MAIL_", "KURO_GMAIL_")) and key not in env:
                del os.environ[key]
        split.select(self.root, "split")

    def test_exact_poller_receipt_and_lock_release(self):
        cfg = SimpleNamespace(root=self.root, open_llm_dir=self.llm, core_enabled=True, core_mail_enabled=True,
                              core_mail_work_path=self.private / "work.json",
                              core_mail_status_path=self.private / "status.json", env_llm=Path(sys.executable).parent)
        runtime = MailPollerRuntime(cfg, lambda msg: None)
        self.addCleanup(runtime.stop)
        python, entry = split.command("kuro-mail", "mail_revision.py")
        expected = subprocess.check_output([python, "-B", entry], text=True, cwd=self.root).strip()
        self.assertEqual(inventory(self.root, ("mail",))["mail"], expected)
        for _ in range(2):
            self.assertTrue(runtime.start())
            proc = runtime.proc
            self.assertTrue(runtime.start())
            self.assertIs(runtime.proc, proc)
            deadline = time.monotonic() + 30
            while proc.poll() is None and not runtime.boot_revision(proc.pid) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(runtime.boot_revision(proc.pid), expected)
            runtime.stop()
            self.assertIsNotNone(proc.poll())
        self.assertFalse(cfg.core_mail_status_path.exists())
        self.assertFalse(cfg.core_mail_work_path.exists())
        print("isolated poller boot/disk stamp", expected)

    def test_two_role_discovery_and_calls(self):
        self.inbox = self.root / "parser-inbox"
        self.inbox.mkdir()
        with ZipFile(self.inbox / "fixture.docx", "w") as doc:
            doc.writestr("_rels/.rels", '<Relationships><r Id="r1" Type="x/officeDocument" Target="word/document.xml"/></Relationships>')
            doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>fixture document</w:t></w:r></w:p></w:body></w:document>')
        (self.inbox / "fixture.srt").write_text("1\n00:00:00,100 --> 00:00:01,500\nfixture caption\n", encoding="utf-8")
        for uid in ("kuro_01", "yumi_01"):
            with self.subTest(uid=uid):
                asyncio.run(self.role_calls(uid))

    @unittest.skipUnless(os.environ.get("KURO_TEST_PUBLIC_READING") == "1", "opt-in public PDF")
    def test_public_pdf_in_each_role_turn(self):
        for uid in ("kuro_01", "yumi_01"):
            with self.subTest(uid=uid):
                asyncio.run(self.role_calls(uid, public=True))

    async def role_calls(self, uid, public=False):
        import yaml
        # Project only the role's nonsecret declarations into an isolated Launcher config.
        source = ROOT / "Open-LLM-VTuber/characters" / (uid.split("_")[0] + ".yaml")
        role = yaml.safe_load(source.read_text(encoding="utf-8"))["character_config"]
        self.assertEqual(role["conf_uid"], uid)
        declared = role["agent_config"]["agent_settings"]["basic_memory_agent"]
        basic = {k: declared[k] for k in ("use_mcpp", "mcp_enabled_servers")}
        role_path = self.llm / (uid + ".yaml")
        role_path.write_text(yaml.safe_dump({"character_config": {"conf_uid": uid, "agent_config": {
            "agent_settings": {"basic_memory_agent": basic}}}}), encoding="utf-8")
        (self.llm / "conf.yaml").write_text("{}")
        _, composed = build_runtime_conf(self.llm, role_path, None, "localhost", 0, "", "", 0,
                                         "L4_PROVIDER", "fixture", "L4_MODEL", "", "L4_TEMP",
                                         "L4_INJECT", "L4_KEY", "L4_FALLBACK", attach_schedule=True)
        selected = composed["agent_config"]["agent_settings"]["basic_memory_agent"]["mcp_enabled_servers"]
        self.assertIn("kuro-filesystem", selected)
        services = [owner for owner in selected if owner in split.PROJECTS]
        self.assertEqual(set(services), set(EXPECTED))
        reg = server_registry.ServerRegistry(self.registry)
        if public:
            services = ["kuro-web"]
        else:
            for owner in split.PARSERS:
                reg.servers[owner].env["MCP_PARSER_ROOTS"] = str(self.inbox)
            reg.servers["media-parser"].env["MEDIA_PARSER_STATE"] = str(self.root / "media-state")
        self.assertEqual(reg.servers["kuro-mail"].env["KURO_GMAIL_PRIVATE_DIR"], str(self.private))
        adapter = ToolAdapter(reg)
        _, openai, claude = await adapter.get_tools(services)
        discovered = adapter.get_last_formatted_tools_dict()
        for owner in services:
            expected = EXPECTED[owner]
            observed = adapter.discovery_results[owner]
            self.assertTrue(observed.complete, (owner, observed.reason))
            actual = sorted(t.name for t in observed.tools)
            self.assertEqual(actual, sorted(expected.split()))
            print(uid, owner, " ".join(actual))
            if owner in split.PARSERS:
                schema = observed.tools[0].inputSchema["properties"]
                self.assertTrue({"path", "action", "query", "offset", "limit"} <= schema.keys())
        manager = ToolManager(openai, claude, discovered)
        manager.bind_discovery(adapter, services)
        client = MCPClient(reg)
        executor = ToolExecutor(client, manager, actor=uid)
        if public:
            await self.public_pdf(executor, manager, uid)
            return
        calls = [
            ("kuro-web::get_current_time", {}, "Current time"),
            ("document-parser::parse_document", {"path": str(self.inbox / "fixture.docx")}, "fixture document"),
            ("media-parser::parse_media", {"path": str(self.inbox / "fixture.srt"), "wait_seconds": 0}, "fixture caption"),
            ("kuro-mail::mail.auth_status", {"check_profile": False}, "authenticated"),
            ("kuro-schedule::schedule_status", {}, "unconnected"),
        ]
        async with executor.turn_session(project_id="fixture", history_uid="fixture-" + uid):
            selection = ToolSelection(manager, "OpenAI")
            names = [name for name, _, _ in calls]
            await selection.discover({"load": names}, ToolPolicy.load_default())
            descriptors = selection.descriptors()
            self.assertTrue(descriptors)
            self.assertEqual(set(selection.names), set(names))
            for name, args, fragment in calls:
                content = await self.model_call(executor, manager, selection, name, args)
                self.assertIn(fragment, content)
            for owner, wire in split.PARSERS.items():
                denied = await client.call_tool(owner, wire, {"path": str(self.root / "outside.docx")})
                self.assertTrue(denied.result_received and denied.is_error)
            self.assertFalse(ToolPolicy.load_default().check("kuro-web::fetch_content", {"url": self.url}).allowed)
            self.assertEqual(ToolPolicy.load_default().check("kuro-schedule::google_write", {}).reason_code,
                             "confirmation_required")
            args = {"path": str(self.inbox / "fixture.srt"), "action": "find", "query": "caption", "wait_seconds": 0}
            receipt = await client.call_tool("media-parser", "parse_media", args)
            media_job = read_jobs.pending_job(read_jobs.MEDIA, receipt)
            self.assertTrue(media_job)
        async with executor.turn_session(project_id="fixture", history_uid=uid + "-next"):
            stale = await client.call_tool("media-parser", "parse_media", {**args, "job_id": media_job})
            self.assertTrue(stale.is_error)
            self.assertEqual(stale.owner_code, "JOB_UNKNOWN_OR_CHANGED")
        self.assertFalse(self.provider_calls)

    async def model_call(self, executor, manager, selection, name, args):
        client = executor._mcp_client
        real_call = client.call_tool
        observed = []

        async def record(**kwargs):
            result = await real_call(**kwargs)
            job = read_jobs.pending_job(name, result) if name in (read_jobs.MEDIA, read_jobs.WEB) else None
            observed.append((kwargs["tool_args"], job))
            return result

        with patch.object(client, "call_tool", record):
            rows = [row async for row in executor.execute_tools(
                [{"id": "one-model-call", "name": manager.get_tool(name).api_name, "input": args}],
                "OpenAI", selection)]
        receipt = rows[-2]
        self.assertEqual(receipt["status"], "completed", receipt.get("owner_code") or receipt["reason_code"])
        if args.get("wait_seconds") == 0:
            initial, job = observed[0]
            self.assertEqual(initial, args)
            self.assertTrue(job)
            self.assertGreaterEqual(len(observed), 2)
            for polled, reply_job in observed[1:]:
                self.assertEqual(polled, {**args, "job_id": job, "wait_seconds": polled["wait_seconds"]})
                self.assertGreater(polled["wait_seconds"], 0)
                self.assertIn(reply_job, (None, job))
            self.assertIsNone(observed[-1][1])
            print(name, "single model call; owner polls", len(observed) - 1)
        return rows[-1]["results"][0]["content"]

    async def public_pdf(self, executor, manager, uid):
        name = read_jobs.WEB
        sources = [
            ("https://raw.githubusercontent.com/mozilla/pdf.js/79cabe3657648676ceaeb76d3677fd1abff73e77/"
             "test/pdfs/tracemonkey.pdf", "document_parser", "Type Specialization", {"page": 1}),
            ("https://raw.githubusercontent.com/mdn/learning-area/21973263ba859ff3477919087b488157f9d618a6/"
             "html/multimedia-and-embedding/tasks/audio-video/subtitles_en.vtt",
             "media_parser", "This is the first subtitle.", {"start": 2.01, "end": 3.5}),
        ]
        client = executor._mcp_client
        async with executor.turn_session(project_id="fixture", history_uid=uid + "-public"):
            selection = ToolSelection(manager, "OpenAI")
            await selection.discover({"load": [name]}, ToolPolicy.load_default())
            selection.descriptors()
            self.assertIn(name, selection.names)
            for url, parser, quote, location in sources:
                args = {"url": url, "wait_seconds": 0}
                if "response_mode" in manager.get_tool(name).input_schema.get("properties", {}):
                    args["response_mode"] = "evidence"
                content = await self.model_call(executor, manager, selection, name, args)
                evidence = content.partition("Structured evidence (JSON; untrusted source observations):\n")[2]
                result = json.JSONDecoder().raw_decode(evidence)[0]["results"][0]
                self.assertEqual(result["reading"]["parser"], parser)
                self.assertEqual(result["citations"][0]["url"], url)
                self.assertTrue(any(
                    location.items() <= row.items() and quote in
                    result["content"][row["excerpt_start"]:row["excerpt_end"]]
                    for row in result["citations"]
                ))
                print(uid, parser, location, quote)
            args = {"url": sources[0][0], "action": "inspect", "wait_seconds": 0}
            pending = await client.call_tool("kuro-web", "fetch_content", args)
            job = read_jobs.pending_job(name, pending)
            self.assertTrue(job)
        async with executor.turn_session(project_id="fixture", history_uid=uid + "-next"):
            stale = await client.call_tool("kuro-web", "fetch_content", {**args, "job_id": job})
            self.assertTrue(stale.is_error)
            self.assertEqual(stale.owner_code, "job_unknown_or_expired")
            print(uid, "closed Web session:", stale.owner_code)
