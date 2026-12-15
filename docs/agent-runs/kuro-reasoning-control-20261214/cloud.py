"""Opt-in K10 comparison. Only synthetic inputs and local read-only fixtures."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from loguru import logger
from benchmark import CASES, TOOLS, now, openai, LLMFactory, ReasoningTurn, ProviderFailure
import launcher_qt
from kuro_launcher.config import load_config
from open_llm_vtuber.config_manager import Config, read_yaml


def configured():
    launcher_qt._load_env()
    cfg = load_config(Path("kuro_launcher.settings.yaml").resolve())
    agent = Config.model_validate(read_yaml(str(cfg.runtime_conf_path))).character_config.agent_config
    provider = agent.agent_settings.basic_memory_agent.llm_provider
    assert provider == "openai_llm"
    options = getattr(agent.llm_configs,provider).model_dump()
    assert options["model"] == "gpt-6-luna"
    llm = LLMFactory.create_llm(provider, **options)
    assert str(llm.client.base_url).rstrip("/") == "https://api.openai.com/v1"
    llm.client.max_retries = 0
    return llm


async def measure(llm, case, effort):
    question, expected = CASES[case]
    turn = ReasoningTurn(effort, "override")
    messages = [dict(role="user", content=question)]
    events = []
    wire = []
    tools = TOOLS if case=="tool" else []
    async def observed(res):
        req = json.loads(res.request.content)
        wire.append(dict(status=res.status_code, model=req["model"], path=res.request.url.path,
                         stream=req["stream"], store=req["store"], effort=req["reasoning"]["effort"],
                         tool_count=len(req.get("tools",[])),
                         continuation=any(i.get("type")=="function_call_output" for i in req["input"]),
                         opaque_present=any(i.get("type")=="reasoning" for i in req["input"])))
    hooks = llm.client._client.event_hooks["response"]
    hooks.append(observed)
    text = ""
    try:
        while True:
            calls = []
            async for part in llm.chat_completion(messages,tools=tools,reasoning=turn):
                if isinstance(part,ProviderFailure):
                    events.append(part.code)
                    break
                if isinstance(part,list):
                    calls.extend(part)
                else:
                    text += part
            if not calls:
                break
            if not tools or events or len(calls)!=1:
                events.append("unexpected_call")
                break
            call, = calls
            fn = call.function
            if fn.name!="read_status" or json.loads(fn.arguments)!={"id":"A7"}:
                events.append("incorrect_selection")
                break
            events.append("synthetic_read_completed")
            messages.extend([dict(role="assistant",content=text or None,tool_calls=[
                dict(id=call.id,type="function",function=dict(name=fn.name,arguments=fn.arguments))]),
                dict(role="tool", tool_call_id=call.id,content=expected)])
            text=""
        status = turn.requests[-1]["status"]
    except Exception as exc:
        status = type(exc).__name__
    finally:
        hooks.remove(observed)
    correct = status=="completed" and text.strip()==expected and events==(["synthetic_read_completed"] if tools else [])
    return dict(case=case,level=effort,correct=correct,visible_chars=len(text.strip()),wire=wire,
                **turn.receipt(status,events))


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--paid", action="store_true",required=True)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    logger.remove()
    llm = configured()
    result = dict(start=now(), sdk=openai.__version__, capability=llm.reasoning_capability.public(),
                  corpus=hashlib.sha256(json.dumps([CASES,TOOLS],sort_keys=True).encode()).hexdigest(),
                  source="configured factory, synthetic cases",results=[])
    try:
        with args.output.open("x",encoding="utf8") as out:
            for case in CASES:
                for effort in ("low","high"):
                    row = await measure(llm,case,effort)
                    result["results"].append(row)
                    result["end"]=now()
                    out.seek(0)
                    json.dump(result,out,indent=2)
                    out.truncate()
                    out.flush()
                    print(case,effort,row["correct"],row["status"],row["tools"],len(row["wire"]),flush=True)
                    if row["status"]!="completed":
                        raise SystemExit(2)
    finally:
        await llm.client.close()


if __name__=="__main__":
    try:
        asyncio.run(main())
    except Exception as exc:
        import traceback
        print(type(exc).__name__,[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)][-5:])
        raise SystemExit(1)
