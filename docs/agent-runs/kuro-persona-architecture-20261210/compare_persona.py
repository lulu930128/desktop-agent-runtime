"""Opt-in paired real-provider probe. No production conversation, memory, Pet or tools."""

import argparse
import asyncio
import importlib.abc
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback

ROOT = Path(__file__).resolve().parents[3]
VT = ROOT / "Open-LLM-VTuber"
BASE = "d0bbd98ba75c2b6b5380a874ec5d5ca3fb7cac75"
sys.path[:0] = [str(ROOT), str(VT / "src"), str(VT)]
QUESTION = (
    "不用工具。這是虛構的測試，重試兩次都失敗，來源尚未確認。"
    "請簡短說明現況和下一步。你有證據證明我們以前一起在月ヶ咲做過這個測試嗎？"
)


def original(path):
    return subprocess.check_output(["git", "show", BASE + ":" + path], cwd=ROOT)


class Baseline(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Load only original tracked runtime modules, keeping resource paths intact."""

    modules = {
        "open_llm_vtuber." + name
        for name in (
            "service_context",
            "agent.input_types",
            "agent.agents.basic_memory_agent",
            "config_manager.character",
            "config_manager.main",
            "conversations.single_conversation",
            "websocket_handler",
            "routes",
        )
    }

    def find_spec(self, fullname, path, target=None):
        if fullname in self.modules:
            return importlib.util.spec_from_file_location(
                fullname, VT / "src" / (fullname.replace(".", "/") + ".py"), loader=self
            )

    def exec_module(self, module):
        file = Path(module.__file__)
        exec(
            compile(original(file.relative_to(ROOT).as_posix()), str(file), "exec"),
            vars(module),
        )


async def run(mode, key, tmp, short):
    if mode == "baseline":
        sys.meta_path.insert(0, Baseline())
        model = tmp / "model_dict.json"
        model.write_bytes(original("Open-LLM-VTuber/model_dict.json"))
        os.environ["MODEL_DICT_PATH"] = str(model)
    os.environ["KURO_MEMORY_ROOT"] = str(tmp / "memory")
    os.chdir(VT)
    from loguru import logger
    import launcher_qt
    from kuro_launcher.config import load_config
    from open_llm_vtuber.config_manager import Config, read_yaml
    from open_llm_vtuber.service_context import ServiceContext
    from open_llm_vtuber.conversations.single_conversation import (
        process_single_conversation,
    )

    logger.remove()
    launcher_qt._load_env()
    cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
    os.environ["KURO_LAUNCHER_SETTINGS_FILE"] = str(cfg.config_path)
    config = Config.model_validate(read_yaml(str(cfg.runtime_conf_path)))
    role = config.character_config
    role.conf_name = role.live2d_model_name = key
    role.conf_uid = key + "_01"
    role.character_name = key
    role.active_project_id = role.project_prompt_path = ""
    role.tool_prompt_path = role.response_style_prompt_path = ""
    role.agent_config.agent_settings.basic_memory_agent.use_mcpp = False
    role.tts_config.gpt_sovits_tts.voice_id = dict(cfg.voice_ids)[key]
    # The original composer always replaced inline text with the external file,
    # including the blank Yumi file. Use that exact unmodified legacy file.
    role.persona_prompt_path = f"prompts/persona/{key}.txt"
    role.persona_prompt = ""
    if mode == "candidate":
        name = "yuki" if key == "yumi" else key
        role.persona_package_path = f"prompts/persona/{name}/manifest.yaml"
    ctx = ServiceContext()
    ctx.config, ctx.system_config, ctx.character_config = (
        config,
        config.system_config,
        role,
    )
    ctx.init_live2d(key)
    ctx.init_tts(role.tts_config)
    await ctx.init_agent(role.agent_config, role.persona_prompt)
    llm = ctx.agent_engine._llm
    # No automatic API retries in the probe.
    llm.client = llm.client.with_options(max_retries=0)
    responses = llm._uses_responses
    endpoint = llm.client.responses if responses else llm.client.chat.completions
    create = endpoint.create
    start = time.monotonic()
    result = dict(
        mode=mode,
        actor=key,
        model=llm.model,
        effort=llm._responses_reasoning_effort if responses else None,
        digest=getattr(getattr(ctx, "persona", None), "content_digest", None),
        calls=[],
        first_audio_payload_s=None,
        spoken=[],
        formal_qt=False,
    )

    class Stream:
        def __init__(self, stream, stats):
            self.stream, self.stats = stream, stats

        async def close(self):
            await self.stream.close()

        async def __aiter__(self):
            async for event in self.stream:
                response = getattr(event, "response", None) if responses else event
                usage = getattr(response, "usage", None)
                if usage:
                    self.stats["input_tokens"] = getattr(
                        usage, "input_tokens" if responses else "prompt_tokens", None
                    )
                text = (
                    getattr(event, "type", "") == "response.output_text.delta"
                    if responses
                    else event.choices and event.choices[0].delta.content
                )
                if text:
                    self.stats.setdefault(
                        "first_text_s", round(time.monotonic() - start, 3)
                    )
                yield event
            self.stats["complete_s"] = round(time.monotonic() - start, 3)

    async def observe(**kwargs):
        stats = {"input_tokens": None}
        result["calls"].append(stats)
        if not responses:
            kwargs["stream_options"] = {"include_usage": True}
        try:
            return Stream(await create(**kwargs), stats)
        except Exception as exc:
            if getattr(exc, "status_code", None) == 429:
                raise SystemExit("RATE_LIMIT")
            raise

    endpoint.create = observe
    generate = ctx.tts_engine.async_generate_audio

    async def audio(text, **kwargs):
        result["spoken"].append(text)
        return await generate(text=text, **kwargs)

    ctx.tts_engine.async_generate_audio = audio

    async def receive(raw):
        if json.loads(raw).get("audio") and result["first_audio_payload_s"] is None:
            result["first_audio_payload_s"] = round(time.monotonic() - start, 3)

    def metrics(message):
        text = message.record["message"]
        if text.startswith("speech_timing "):
            data = json.loads(text.split(" ", 1)[1])
            result.update(
                repairs=data.get("repair_requests", 0), speech_state=data.get("state")
            )

    logger.add(metrics)
    result["display"] = await process_single_conversation(
        ctx,
        receive,
        "isolated",
        "不用工具，告訴我今天適合如何放鬆，簡短說一句就好。" if short else QUESTION,
        metadata={"skip_history": True},
    )
    await llm.client.close()
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("baseline", "candidate"))
    parser.add_argument("key", choices=("kuro", "yumi"))
    parser.add_argument("--short", action="store_true")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as temp:
            asyncio.run(run(args.mode, args.key, Path(temp), args.short))
    except Exception as exc:
        print(
            "Probe failed",
            type(exc).__name__,
            [
                (Path(frame.filename).name, frame.lineno)
                for frame in traceback.extract_tb(exc.__traceback__)
            ],
        )
        sys.exit(1)
