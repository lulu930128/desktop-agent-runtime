"""Process loss between a real isolated Workspace write and its local receipt."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
VT = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(ROOT), str(VT / "src"), str(VT)]

OWNER = "project-workspace"
WRITE = OWNER + "::create_text_file"
READ = OWNER + "::get_write_operation"
DATA = "synthetic demo only — 一次寫入\n"


def setup(tmp):
    component = Path("C:/GPT_MCPtool/project_reading/dist/src/index.js")
    assert component.is_file()
    (tmp / "demo" / "notes").mkdir(parents=True)
    (tmp / "policy.json").write_text(json.dumps({
        "version": 1, "enabled": True, "rules": [
            {"root": "demo", "path": "notes/**", "operations": ["create_text_file"], "extensions": [".txt"]}
        ], "deny": [],
    }), encoding="utf8")
    env = dict(WORKSPACE_MCP_ROOTS="demo=" + str(tmp / "demo"), WORKSPACE_MCP_DEFAULT_ROOT="demo",
               WORKSPACE_MCP_WRITE_POLICY=str(tmp / "policy.json"), WORKSPACE_MCP_WRITE_STATE_DIR=str(tmp / "state"),
               TMP=str(tmp), TEMP=str(tmp), TMPDIR=str(tmp))
    (tmp / "source.json").write_text(json.dumps({"mcp_servers": {OWNER: dict(command=shutil.which("node"),
        args=[str(component)], env=env, cwd=str(tmp), allowed_tools=["create_text_file","get_write_operation"])}}), encoding="utf8")


async def exercise(tmp, oid, crash):
    from loguru import logger
    logger.remove()
    from open_llm_vtuber.mcpp.mcp_client import MCPClient
    from open_llm_vtuber.mcpp.tool_manager import ToolSelection, ToolManager
    from open_llm_vtuber.mcpp.tool_adapter import ToolAdapter
    from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
    from open_llm_vtuber.mcpp.server_registry import ServerRegistry
    from open_llm_vtuber.mcpp.operation_journal import OperationJournal
    from open_llm_vtuber.agent_workspace.store import Journal
    registry = ServerRegistry(tmp / "source.json")
    assert registry.servers[OWNER].env["WORKSPACE_MCP_ROOTS"] == "demo=" + str(tmp / "demo")
    adapter = ToolAdapter(registry)
    _, o, c = await adapter.get_tools([OWNER])
    mgr = ToolManager(o, c, adapter.get_last_formatted_tools_dict())
    mgr.bind_discovery(adapter, [OWNER])
    assert set(mgr.tools) == {WRITE,READ} and not mgr.tools[WRITE].read_only
    journal = Journal(tmp / "work/state.sqlite3")
    operations = OperationJournal(journal)
    calls = []

    class Transport(MCPClient):
        async def call_tool(self, **kw):
            calls.append(kw["tool_name"])
            reply = await super().call_tool(**kw)
            data = reply.structured_content or {}
            print("reply", kw["tool_name"], reply.status, reply.reason_code, data.get("ok"),
                  data.get("changed"), data.get("replayed"), flush=True)
            if crash and kw["tool_name"] == "create_text_file":
                assert data["ok"] and data["changed"] and data["operation_id"] == oid
                assert (tmp / "demo/notes/example.txt").read_bytes().decode("utf8") == DATA
                # Close the child transport, then die before ToolExecutor can see the reply.
                await self.aclose()
                os._exit(85)
            return reply

    def session(actor):
        executor = ToolExecutor(Transport(registry), mgr)
        executor.bind_operations(operations, actor)
        return executor, ToolSelection(mgr, "OpenAI")

    async def invoke(pair, tool, arguments):
        executor, selection = pair
        selection.history_uid = "history-test"
        selection.turn_id = uuid4().hex
        await selection.discover({"load": [tool]}, executor._tool_policy)
        selection.descriptors()
        async with executor.turn_session():
            events = [e async for e in executor.execute_tools(
                [dict(name=tool, id=uuid4().hex, input=arguments)], "OpenAI", selection)]
        final = events[-2]
        print("consumer", tool, final.get("outcome"), final.get("reason_code"), flush=True)
        return final

    args = dict(root="demo", path="notes/example.txt", operation_id=oid, content=DATA)
    if crash:
        await invoke(session("kuro_01"), WRITE, args)
        raise AssertionError("crash not reached")

    assert len(operations.pending("kuro_01")) == 1 and not operations.pending("yumi_01")
    fresh = dict(args, operation_id=str(uuid4()))
    peer = await invoke(session("yumi_01"), WRITE, fresh)
    assert peer["reason_code"] == "operation_pending" and oid not in json.dumps(peer)
    resumed = session("kuro_01")
    blocked = await invoke(resumed, WRITE, fresh)
    assert blocked["outcome"] == "result_unknown" and blocked["operation_id"] == oid and not calls
    wrong = await invoke(resumed, READ, dict(operation_id=str(uuid4())))
    assert not wrong["settled"] and operations.pending("kuro_01")
    recovered = await invoke(resumed, READ, dict(operation_id=oid))
    assert recovered["settled"] == [blocked["receipt_key"]] and not operations.pending("kuro_01")
    same_turn = await invoke(resumed, WRITE, fresh)
    assert same_turn["outcome"] == "receipt_replayed"
    journal.close()
    journal = Journal(tmp / "work/state.sqlite3")
    operations = OperationJournal(journal)
    known = await invoke(session("kuro_01"), WRITE, args)
    assert known["outcome"] == "receipt_replayed"
    mismatch = await invoke(session("kuro_01"), WRITE, dict(args, content="changed"))
    assert mismatch["reason_code"] == "operation_id_conflict"
    assert calls == ["get_write_operation", "get_write_operation"]
    assert len(list((tmp / "state/operations").glob("*.json"))) == 1
    assert (tmp / "demo/notes/example.txt").read_bytes().decode("utf8") == DATA
    rows = [str(dict(r)) for r in journal.db.execute("SELECT * FROM commands")]
    assert len(rows)==1 and "example.txt" not in rows[0] and "synthetic demo only" not in rows[0]
    journal.close()
    print("one_write_two_real_lookups_and_two_reopens_verified", flush=True)


def simulate_interruption(tmp):
    oid = str(uuid4())
    setup(tmp)
    env = dict(os.environ, KURO_TOOL_POLICY_PATH=str(VT / "tool_policy.json"))
    result = subprocess.run([sys.executable,"-B","-X","utf8",str(Path(__file__).resolve()),
                             "--live","--child",oid], cwd=tmp, env=env, timeout=60)
    assert result.returncode == 85
    return oid


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true", required=True)
    p.add_argument("--child")
    args = p.parse_args()
    if args.child:
        asyncio.run(exercise(Path.cwd(), args.child, True))
        return
    with tempfile.TemporaryDirectory(prefix="tool-owner-") as folder:
        tmp = Path(folder).resolve()
        oid = simulate_interruption(tmp)
        os.environ["KURO_TOOL_POLICY_PATH"] = str(VT / "tool_policy.json")
        asyncio.run(exercise(tmp, oid, False))


if __name__ == "__main__":
    main()
