"""Opt-in real Workspace -> host -> split parser; only synthetic temporary roots."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy
from open_llm_vtuber.mcpp.turn_scope import TurnScope

VT = Path(__file__).resolve().parents[1]
SOURCE = "project-workspace::read_file"
MEDIA = "media-parser::parse_media"
DOC = "document-parser::parse_document"


@unittest.skipUnless(os.environ.get("KURO_VERIFY_HANDOFF") == "1", "requires installed local stdio services")
class Handoff(unittest.IsolatedAsyncioTestCase):
    async def test_owner_bytes_and_revalidation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            cap = root / "test.srt"
            cap.write_text("1\n00:00:01,000 --> 00:00:02,500\nA synthetic caption.\n", encoding="utf8")
            with ZipFile(root / "test.docx", "w") as doc:
                doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>A synthetic document.</w:t></w:r></w:p></w:body></w:document>')
                doc.writestr("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
                doc.writestr("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
                doc.writestr("word/media/padding", b"x" * 70000)
            # Reuse only the installed executable entry, never production grants.
            definition = json.loads((VT / "mcp_servers.json").read_text(encoding="utf8"))["mcp_servers"]["project-workspace"]
            path = Path(tmp) / "mcp_servers.json"
            path.write_text(json.dumps({"mcp_servers": {"project-workspace": {
                "command": definition["command"], "args": definition["args"],
                "allowed_tools": ["read_file"], "env": {"WORKSPACE_MCP_ROOTS": "fixture=" + str(root),
                "WORKSPACE_MCP_DEFAULT_ROOT": "fixture"}}}}), encoding="utf8")
            reg = ServerRegistry(path)
            reg.split_mode = "split"
            reg._load_split_services()
            owners = ["project-workspace", "media-parser", "document-parser"]
            adapter = ToolAdapter(reg)
            _, oa, cl = await adapter.get_tools(owners)
            manager = ToolManager(oa, cl, adapter.get_last_formatted_tools_dict())
            manager.bind_discovery(adapter, owners)
            policy = ToolPolicy(json.loads((VT / "tool_policy.json").read_text(encoding="utf8")))
            executor = ToolExecutor(MCPClient(reg), manager, actor="fixture-a")
            executor._tool_policy = policy
            selection = ToolSelection(manager, "OpenAI")
            await selection.discover({"load": [SOURCE, MEDIA, DOC]}, policy)
            selection.descriptors()

            async def call(name, args, selected=selection):
                events = [e async for e in executor.execute_tools(
                    [{"id": "fixture", "name": manager.tools[name].api_name, "input": args}], "OpenAI", selected)]
                return events[-2]["status"], events[-1]["results"][0]["content"]

            async def reference(name):
                return await call(SOURCE, dict(root="fixture", path=name, format="binary", delivery="inline",
                                               length=0, includeSha256=True))

            async with executor.turn_session():
                for filename, parser, marker in (("test.docx", DOC, "synthetic document"), ("test.srt", MEDIA, "synthetic caption")):
                    status, data = await reference(filename)
                    self.assertEqual(status, "completed", data)
                    ref = json.loads(data)["file_ref"]
                    self.assertNotIn("base64", data)
                    args = {"path": ref, "action": "read"}
                    if parser == MEDIA:
                        args["wait_seconds"] = 0
                    status, data = await call(parser, args)
                    self.assertEqual(status, "completed", data)
                    self.assertIn(marker, data)
                class ParserOnly(TurnScope):
                    def allows(self, name, args):
                        return name == MEDIA
                limited = ToolSelection(manager, "OpenAI", ParserOnly())
                await limited.discover({"load": [MEDIA]}, policy)
                limited.descriptors()
                self.assertIn("turn_source_restricted", (await call(MEDIA, args, limited))[1])
                executor.bind_operations(None, "fixture-b")
                self.assertIn("file_ref_unavailable", (await call(MEDIA, args))[1])
                executor.bind_operations(None, "fixture-a")
                cap.write_text("CHANGED", encoding="utf8")
                self.assertNotEqual((await call(MEDIA, args))[0], "completed")
                self.assertNotEqual((await reference("../outside"))[0], "completed")
                self.assertNotEqual((await call(MEDIA, {"path": str(cap)}))[0], "completed")
            async with executor.turn_session():
                self.assertIn("file_ref_unavailable", (await call(MEDIA, args))[1])
