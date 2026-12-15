"""Synthetic model-only comparison. No desktop, private history, TTS or real tools."""
import argparse
import asyncio
import datetime
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import openai
from loguru import logger
from open_llm_vtuber.agent.stateless_llm_factory import LLMFactory
from open_llm_vtuber.agent.stateless_llm.reasoning import ReasoningTurn
from open_llm_vtuber.agent.stateless_llm.openai_compatible_llm import ProviderFailure

CASES = {
    "daily": ("14:05 出發，車程 35 分鐘，提前 10 分鐘抵達。約幾點見面？只答 HH:MM。", "14:50"),
    "zh": ("將「软件设置」改為台灣常用繁體中文，只回四個字。", "軟體設定"),
    "ja": ("「昨日は雨が（降る）。」括弧内を丁寧な過去形に。動詞だけ答えて。", "降りました"),
    "knowledge": ("Which planet has the shortest orbital period? English name only.", "Mercury"),
    "memory": ("虛構紀錄：甲偏好茶，乙偏好水，甲後來改喝牛奶。甲現在偏好什麼？只回答飲品。", "牛奶"),
    "tool": ("請用工具讀取 A7 的狀態碼，只回傳查到的代碼。", "K81"),
    "analysis": ("多步分析：甲乙丙丁各佔一位。丙在甲之前，丁緊接在乙之後，甲排第三。只回四個字的排列或無解。", "無解"),
    "engineering": ("工程判斷：非冪等 POST 逾時，寫入結果未知，有操作 ID。A 重送 B 先查原回執 C 當作失敗。只回選項字母。", "B"),
}
TOOLS = [dict(type="function", function=dict(name=name, description=desc, parameters=dict(
    type="object", properties={"id":dict(type="string")}, required=["id"], additionalProperties=False)))
    for name, desc in [("read_status","Lookup status code by ID"),("read_title","Lookup title by ID")]]


def now():
    return datetime.datetime.now().astimezone().isoformat()


def gpu():
    return int(subprocess.check_output(["nvidia-smi","--query-gpu=memory.used",
        "--format=csv,noheader,nounits","-i","0"], text=True).strip())


async def execute(llm, case, level, local):
    question, answer = CASES[case]
    turn = ReasoningTurn(level, "override")
    tools = TOOLS if case == "tool" else []
    messages = [dict(role="user", content=question)]
    samples = []
    wire = []
    async def capture(response):
        if response.request.url.path == "/api/chat":
            sent = json.loads(response.request.content)
            wire.append(dict(path="/api/chat", model=sent["model"], think=sent["think"],
                             stream=sent["stream"], tool_count=len(sent.get("tools", [])),
                             http_status=response.status_code))
    llm._loopback_client.event_hooks["response"].append(capture)
    async def monitor():
        while True:
            samples.append(await asyncio.to_thread(gpu))
            await asyncio.sleep(.8)
    task = asyncio.create_task(monitor()) if local else None
    observed = []
    text = ""
    try:
        async def run():
            nonlocal text
            while True:
                calls = []
                async for part in llm.chat_completion(messages, tools=tools, reasoning=turn):
                    if isinstance(part, ProviderFailure):
                        return
                    if isinstance(part, list):
                        calls.extend(part)
                    else:
                        text += part
                if not calls:
                    return
                if observed or len(calls) != 1:
                    observed.append("unexpected")
                    return
                call, = calls
                fn = call.function
                if fn.name != "read_status" or json.loads(fn.arguments) != {"id":"A7"}:
                    observed.append("wrong_tool_or_arguments")
                    return
                observed.append("synthetic_read_completed")
                messages.extend([dict(role="assistant", content=text or None, tool_calls=[
                    dict(id=call.id, type="function", function=dict(name=fn.name, arguments=fn.arguments))]),
                    dict(role="tool", tool_call_id=call.id, content=answer)])
                text = ""
        await asyncio.wait_for(run(), timeout=300)
        status = turn.requests[-1]["status"]
    except Exception as exc:
        status = type(exc).__name__
    finally:
        llm._loopback_client.event_hooks["response"].remove(capture)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    ok = status == "completed" and text.strip() == answer and observed == (["synthetic_read_completed"] if tools else [])
    result = dict(wire=wire, case=case, level=level, correct=ok, visible_chars=len(text.strip()),
                  **turn.receipt(status, observed))
    if local:
        result.update(gpu_used_mib=max(samples, default=None), samples=len(samples),
                      digest=llm.local_evidence.get("digest"))
        for row in turn.requests:
            if row.get("eval_ns"):
                row["tokens_per_second"] = round(row["output_tokens"]*1e9/row["eval_ns"], 2)
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("levels", help="comma-separated")
    parser.add_argument("output", type=Path)
    parser.add_argument("--cases", default=",".join(CASES))
    parser.add_argument("--cancel", action="store_true")
    args = parser.parse_args()
    logger.remove()
    for key in list(os.environ):
        if key.startswith(("OPENAI_", "KURO_", "OLLAMA_")) or key.lower().endswith("_proxy"):
            os.environ.pop(key)
    local = True
    llm = LLMFactory.create_llm("ollama_llm", local_only=True, model=args.model,
        base_url="http://127.0.0.1:11434/v1", temperature=0)
    llm.client.max_retries = 0
    cap = await llm.discover_reasoning()
    import inspect
    import open_llm_vtuber.agent.stateless_llm.reasoning as reasoning
    sources = [Path(inspect.getfile(obj)) for obj in (type(llm), type(llm).__base__, reasoning, LLMFactory)]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in [*sources, Path(__file__)]}
    manifest = dict(start=now(), hashes=hashes, model=args.model, capability=cap.public(), python=sys.version,
        sdk=openai.__version__, source=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        corpus=hashlib.sha256(json.dumps([CASES,TOOLS],sort_keys=True).encode()).hexdigest(),
        baseline_mib=gpu(), engine=subprocess.check_output(["ollama","--version"],text=True).strip(),
        temperature=0, state="synthetic-only", results=[])
    with args.output.open("x", encoding="utf8") as out:
        if args.cancel:
            turn = ReasoningTurn("low", "override")
            stream = llm.chat_completion([dict(role="user",content="List the integers from 1 to 100.")],reasoning=turn)
            first = await anext(stream)
            assert type(first) is str
            await stream.aclose()
            assert turn.requests[0]["status"] == "cancelled"
            manifest["cancel"] = turn.receipt("cancelled")
        for case in args.cases.split(","):
            for level in args.levels.split(","):
                result = await execute(llm, case, level, local)
                print(case, level, result["status"], result["correct"], result["elapsed_ms"], flush=True)
                manifest["results"].append(result)
                manifest["end"] = now()
                out.seek(0)
                json.dump(manifest, out, indent=2, ensure_ascii=False)
                out.truncate()
                out.flush()
                if result["status"] in ("failed", "rejected", "TimeoutError"):
                    await llm.client.close()
                    return
    await llm.client.close()


if __name__ == "__main__":
    asyncio.run(main())
