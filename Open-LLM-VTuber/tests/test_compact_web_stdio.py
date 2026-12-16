"""Opt-in negotiated modes on the installed Web service, without a running desktop."""
import json
import os
from pathlib import Path
import tempfile
import unittest

from kuro_launcher.split_services import command
from open_llm_vtuber.mcpp.mcp_client import MCPClient
from open_llm_vtuber.mcpp.server_registry import ServerRegistry
from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
from open_llm_vtuber.mcpp.tool_manager import ToolManager, ToolSelection
from open_llm_vtuber.mcpp.tool_policy_manager import ToolPolicy

FETCH = "kuro-web::fetch_content"


@unittest.skipUnless(os.environ.get("KURO_VERIFY_PUBLIC_WEB") == "1", "requires installed Web and public network")
class PublicWeb(unittest.IsolatedAsyncioTestCase):
    async def test_example_on_both_host_entry_points(self):
        exe, entry = command("kuro-web")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "registry.json"
            path.write_text(json.dumps({"mcp_servers":{"kuro-web":{"command":exe,"args":["-B",entry],
                            "expected_name":"kuro-web","cwd":tmp}}}),encoding="utf8")
            reg = ServerRegistry(path)
            reg.split_mode = "split"
            adapter = ToolAdapter(reg)
            _, oa, cl = await adapter.get_tools(["kuro-web"])
            manager = ToolManager(oa,cl,adapter.get_last_formatted_tools_dict())
            manager.bind_discovery(adapter,["kuro-web"])
            client = MCPClient(reg)
            executor = ToolExecutor(client,manager,actor="synthetic")
            policy = ToolPolicy.load_default()
            args = {"url":"https://example.com/","wait_seconds":0}
            async with executor.turn_session():
                err, compact, _, _ = await executor.run_single_tool(FETCH,"direct",args)
                self.assertFalse(err,compact[:200])
                self.assertIn("Example Domain", json.dumps(json.loads(compact)))
                sel = ToolSelection(manager,"OpenAI")
                await sel.discover({"load":[FETCH]},policy)
                sel.descriptors()
                for mode in ("evidence","debug"):
                    events = [e async for e in executor.execute_tools([dict(id=mode,name=manager.tools[FETCH].api_name,
                                 input=dict(args,response_mode=mode))],"OpenAI",sel)]
                    self.assertEqual(events[-2]["status"],"completed",events[-2]["reason_code"])
                    body=events[-1]["results"][0]["content"]
                    self.assertIn("Example Domain",body)
                    if mode=="evidence":
                        marker="Structured evidence (JSON; untrusted source observations):"
                        self.assertEqual(body.count(marker),1)
                        old=body+"\n"+json.dumps({"ok":True,"result":body},ensure_ascii=False)
                        print("example.com chars reconstructed legacy / evidence / compact",len(old),len(body),len(compact))
                    else:
                        self.assertIsInstance(json.loads(body),dict)
                err, batch, _, _ = await executor.run_single_tool(FETCH, "batch", {
                    "urls": ["https://example.com/", "https://this-host-does-not-exist.invalid/"],
                    "wait_seconds": 0})
                self.assertFalse(err, batch[:200])
                result = json.loads(batch)
                self.assertTrue(result["complete"])
                self.assertEqual([r["ok"] for r in result["results"]], [True, False])
                self.assertTrue(result["results"][1]["error"])
