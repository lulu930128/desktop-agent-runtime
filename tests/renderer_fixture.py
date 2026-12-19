"""Loopback integration fixture. Real workspace turn owner, isolated History, scripted Responses SDK."""
import asyncio
import json
import socket
from types import SimpleNamespace as NS
import inspect
import sys

import uvicorn
from test_lululab_runtime import WorkspaceTest
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import AsyncLLM
from open_llm_vtuber.agent.stateless_llm.reasoning import ReasoningTurn


SHOWCASE = '## 每週步行紀錄\n\n| 星期 | 距離 | 路線 |\n|---|---:|---|\n| 一 | 2.4 km | 河岸步道 |\n| 三 | 3.1 km | 林間小徑 |\n\n> 每次散步後記錄里程。\n\n- 計算平均距離 $\\bar{x}=\\frac{1}{n}\\sum x_i$\n\n```python\ndef distance(steps):\n    return steps * 0.75\n```\n\n\n```agent-ui\n{"type": "chart", "title": "每週里程變化", "items": [{"label": "河岸", "value": -0.24}, {"label": "森林", "value": 0.36}]}\n```\n\n```agent-ui\n{"type": "stats", "title": "本週統計", "items": [{"label": "河岸", "value": "沿河岸步道散步"}, {"label": "森林", "value": "走林間小徑"}]}\n```\n\n```agent-ui\n{"type": "timeline", "title": "散步時間軸", "items": [{"label": "河岸", "value": "沿河岸步道散步"}, {"label": "森林", "value": "走林間小徑"}]}\n```\n\n```agent-ui\n{"type": "flow", "title": "行前準備", "items": [{"label": "河岸", "value": "沿河岸步道散步"}, {"label": "森林", "value": "走林間小徑"}]}\n```\n\n```agent-ui\n{"type": "details", "title": "路線備註", "items": [{"label": "河岸", "value": "沿河岸步道散步"}, {"label": "森林", "value": "走林間小徑"}]}\n```\n\n```agent-ui\n{"type": "options", "title": "選擇步行路線", "items": [{"label": "河岸", "value": "沿河岸步道散步"}, {"label": "森林", "value": "走林間小徑"}]}\n```\n\n```html\n<button>一般 HTML 範例</button>\n```\n\n```agent-html\n<style>body{font:18px system-ui;color:#305944;padding:1em}button{padding:.5em}</style>\n<button onclick="this.textContent=\'已完成一圈\'">記錄一圈</button>\n```\n'


class Script:
    def __init__(self, params):
        self.params = params

    async def close(self):
        pass

    async def __aiter__(self):
        prompt = str(self.params["input"][-1])
        if self.params["input"][-1].get("type") == "function_call_output" and any(
                t["name"].startswith("project-workspace") or "list_projects" in t["name"] for t in self.params.get("tools",[])) and not any(
                row.get("call_id") == "demo-project" for row in self.params["input"]):
            tool = next(t["name"] for t in self.params["tools"] if "list_projects" in t["name"])
            yield NS(type="response.output_item.done",output_index=0,item=NS(type="function_call",
                     name=tool,call_id="demo-project",arguments="{}"))
        elif "工具測試" in prompt and self.params.get("tools") and self.params["input"][-1].get("role")=="user":
            yield NS(type="response.output_text.delta", delta="先查看工具。")
            await asyncio.sleep(.55)
            yield NS(type="response.output_item.done", output_index=0, item=NS(type="function_call",
                     name="kuro_discover", call_id="demo-call", arguments='{"load":["project-workspace::list_projects"]}'))
        else:
            if "等待測試" in prompt:
                yield NS(type="response.reasoning_summary_text.done",text="正在比較步行紀錄。")
                await asyncio.sleep(58)
            if "錯誤測試" in prompt:
                raise ConnectionError("fixture")
            if "排版測試" in prompt:
                example, closing = SHOWCASE.rsplit("```",1)
                yield NS(type="response.output_text.delta",delta=example)
                await asyncio.sleep(1.2)
                yield NS(type="response.output_text.delta",delta="```"+closing)
                await asyncio.sleep(.3)
                yield NS(type="response.completed")
                return
            for text in ["第一段正文。", "\n\n第二段正文。", "\n<<<KURO_", "SPEECH_V2>>>", '{"speech":"fixture-private-lane"}']:
                await asyncio.sleep(.6)
                yield NS(type="response.output_text.delta", delta=text)
        yield NS(type="response.completed")


def install(ctx):
    from mcp.types import Tool
    from open_llm_vtuber.mcpp.types import FormattedTool, DiscoveryResult
    from open_llm_vtuber.mcpp.tool_manager import ToolManager
    from open_llm_vtuber.mcpp.tool_executor import ToolExecutor
    from open_llm_vtuber.mcpp.tool_result import ToolResult
    name = "project-workspace::list_projects"
    adapter = ctx.tool_manager.adapter
    schema = {"type":"object","properties":{}}
    wires = {name:FormattedTool(schema,"project-workspace",canonical_id=name,wire_name="list_projects",read_only=True)}
    adapter.discovery_results["project-workspace"] = DiscoveryResult("project-workspace",
        tools=[Tool(name="list_projects",inputSchema=schema)],complete=True)
    manager = ToolManager(*adapter.format_tools_for_api(wires),wires)
    manager.bind_discovery(adapter,["project-workspace"])
    ctx.tool_manager = ctx.agent_engine._tool_manager = manager
    ctx.tool_executor = ctx.agent_engine._tool_executor = ToolExecutor(ctx.mcp_client,manager,actor=ctx.character_config.conf_uid)
    async def call(**kw):
        await asyncio.sleep(1.4)
        return ToolResult(structured_content={"projects":["sample"]})
    ctx.mcp_client.call_tool.side_effect = call
    llm = ctx.agent_engine._llm
    from open_llm_vtuber.agent.stateless_llm.reasoning import capability
    llm.reasoning_capability = capability("openai_compatible_llm","gpt-6-astra",llm.base_url)
    llm.support_tools = True
    async def create(**params):
        return Script(params)
    llm.client = NS(base_url=llm.base_url,responses=NS(create=create))
    async def stream(messages, system=None, tools=None, **kwargs):
        turn = kwargs.get("reasoning") or ReasoningTurn()
        row = {"mapped":"high"}
        async for event in AsyncLLM._responses_completion(llm,messages,system,tools,turn,row):
            yield event
    llm.chat_completion = stream


async def main():
    suite = WorkspaceTest()
    await suite.asyncSetUp()
    for ctx in (suite.kuro,suite.yuki):
        install(ctx)
    suite.g.token = "renderer-fixture-" + "x"*32
    sock=socket.socket()
    sock.bind(("127.0.0.1",0))
    server=uvicorn.Server(uvicorn.Config(suite.app, lifespan="off",log_level="error",access_log=False))
    print(json.dumps({"port":sock.getsockname()[1]}),flush=True)
    async def stop():
        await asyncio.to_thread(sys.stdin.readline)
        server.should_exit=True
    stop_task=asyncio.create_task(stop())
    try:
        await server.serve(sockets=[sock])
    finally:
        stop_task.cancel()
        while suite._cleanups:
            fn,args,kw=suite._cleanups.pop()
            result=fn(*args,**kw)
            if inspect.isawaitable(result):
                await result


if __name__ == "__main__":
    asyncio.run(main())
