"""Run synthetic chat and journal consumers on local Ollama. No live Qt or tools."""
import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch, AsyncMock
from uuid import uuid4

from loguru import logger
from test_multilingual_speech import ConversationTests
from kuro_launcher.config import read_reasoning, update_reasoning
from open_llm_vtuber.agent.stateless_llm_factory import LLMFactory
from open_llm_vtuber.agent_workspace import author, store
from open_llm_vtuber.conversations.conversation_handler import handle_conversation_trigger
from open_llm_vtuber import chat_event_manager

MODEL = "qwen3.8:latest"
OPTIONS = dict(model=MODEL, temperature=0, base_url="http://127.0.0.1:11434/v1")


def isolate():
    for key in list(os.environ):
        if key.startswith(("OPENAI_", "KURO_", "OLLAMA_")) or key.lower().endswith("_proxy"):
            os.environ.pop(key)
    logger.remove()

async def discover():
    llm = LLMFactory.create_llm("ollama_llm", local_only=True, **OPTIONS)
    try:
        print(json.dumps((await llm.discover_reasoning()).public()))
    finally:
        await llm.client.close()


async def run(out, packet=None):
    fixture = ConversationTests()
    fixture.setUp()
    llm = LLMFactory.create_llm("ollama_llm", local_only=True, **OPTIONS)
    report = {"model":MODEL, "synthetic":True, "productionAdoption":False}
    try:
        role = "fixture"
        if packet:
            fixture.settings.write_text(packet["settings"], encoding="utf8")
            assert read_reasoning(fixture.settings,role,MODEL)["preference"] == "low"
            payload = packet["payload"]
            assert payload["conf_uid"] == role and payload["type"] == "text-input"
            assert payload["text"] == "請只回答 31 加 12 的數字。" and not payload.get("images") and not payload.get("files")
        else:
            snapshot = read_reasoning(fixture.settings, role, MODEL)
            update_reasoning(fixture.settings, role, MODEL, "low", snapshot["revision"])
            payload = dict(type="text-input", client_uid="client", reasoning_effort="medium", text="請只回答 31 加 12 的數字。")
        report["wire"] = []
        async def capture(response):
            if response.request.url.path == "/api/chat":
                body = json.loads(response.request.content)
                report["wire"].append(dict(model=body["model"], think=body["think"], http_status=response.status_code))
        llm._loopback_client.event_hooks["response"].append(capture)
        context, _, _ = fixture.context([])
        context.agent_engine._set_llm(llm)
        context.tts_engine = None
        transcript = fixture.settings.parent/"chat_history"/role/"fixture-history.json"
        transcript.parent.mkdir(parents=True)
        transcript.write_text("[]")
        agent = "open_llm_vtuber.agent.agents.basic_memory_agent."
        with patch.object(chat_event_manager, "_get_safe_history_path", return_value=str(transcript)), \
                patch(agent+"suppressed_sources",return_value=set()), \
                patch("open_llm_vtuber.personal_experience.centrally_managed_turn",return_value=False), \
                patch.object(context.agent_engine, "_recall_for_turn",AsyncMock(return_value="")), \
                patch("open_llm_vtuber.conversations.single_conversation.formation_policy_digest",return_value=""):
            tasks = {}
            await handle_conversation_trigger(payload["type"],payload,payload["client_uid"],context,
                NS(send_text=fixture.send), {}, {}, NS(get_client_group=lambda uid:None), {}, tasks, AsyncMock())
            answer = await tasks[payload["client_uid"]]
            assert report["wire"] == [dict(model=MODEL, think="medium", http_status=200)]
            report["start"] = next(dict(type="control", text=e["text"], turn_id=e["turn_id"])
                                   for e in fixture.send.events if e.get("text") == "conversation-chain-start")
            report["chat_correct"] = "43" in answer
            events = chat_event_manager.read_history_events(role, context.history_uid, event_types={"model_usage"})
            report["history"] = [e["detail"] for e in events]
            report["ws"] = [e for e in fixture.send.events if e.get("type")=="model-usage"]
        config = NS(agent_settings=NS(basic_memory_agent=NS(llm_provider="ollama_llm")),
                    llm_configs=NS(ollama_llm=NS(model_dump=lambda:dict(OPTIONS))),
                    conversation_agent_choice="basic_memory_agent")
        profile = NS(local_only=True, character_config=NS(conf_uid=role,character_name="Fixture",agent_config=config))
        persona = NS(static_text="Synthetic participant",expression=lambda locale:"",content_digest="fixture",revision=1)
        journal = store.Journal(fixture.settings.parent/"work.sqlite3")
        try:
            cmd = dict(action="create", operation=uuid4().hex, mode="discuss", actors=[role], topic="只回答 7 加 5 的數字。")
            key = journal.execute(cmd, {role}, {})["job"]
            step = journal.claim(key, journal.step(key,0))
            result = await author.compose(profile, persona, journal.job(key), dict(step,selfVersion=0), [],
                                          {}, None, {role:"Fixture"})
            journal.finish(step,result,"fixture")
            stored = journal.detail(key)["steps"][0]
            report.update(work=stored["result"]["reasoning"], work_state=stored["state"],
                          work_correct="12" in stored["result"]["text"],
                          replay=journal.execute(cmd, {role}, {})["replay"])
        finally:
            journal.close()
    except Exception as e:
        report["error"] = type(e).__name__
        import traceback
        report["failure"] = [(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(e.__traceback__)]
        if isinstance(e,store.WorkError):
            report["code"] = str(e)
            report["telemetry"] = getattr(e, "telemetry", {})
    finally:
        await llm.client.close()
        for item in reversed(fixture.patches):
            item.stop()
        fixture.temp.cleanup()
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2),encoding="utf-8")
    print(report.keys())
    assert report.get("chat_correct") and report.get("work_correct") and report["replay"]
    assert report["work"]["requests"][0]["sent"] == "low"
    assert report["history"][0]["requests"] == report["ws"][0]["requests"]
    assert report["history"][0]["requests"][0]["sent"] == "medium"


if __name__ == "__main__":
    isolate()
    if sys.argv[1] == "--capability":
        asyncio.run(discover())
        sys.exit(0)
    target = Path(sys.argv[1])
    if target.exists():
        raise FileExistsError(target)
    asyncio.run(run(target, json.load(sys.stdin) if "--from-qt" in sys.argv else None))
