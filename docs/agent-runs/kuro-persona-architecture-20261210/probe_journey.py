"""Opt-in real product model and local clock probe, isolated from live sessions and audio."""

import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
VT = ROOT / "Open-LLM-VTuber"
sys.path[:0] = [str(ROOT), str(VT / "src"), str(VT), str(VT / "tests")]


def run():
    from loguru import logger
    import launcher_qt
    from kuro_launcher.config import load_config
    from open_llm_vtuber.agent.agent_factory import StatelessLLMFactory
    from open_llm_vtuber.config_manager import Config, read_yaml
    from open_llm_vtuber.mcpp.mcp_client import MCPClient
    from test_persona_journey import PersonaJourney, history, single

    logger.remove()
    launcher_qt._load_env()
    cfg = load_config(ROOT / "kuro_launcher.settings.yaml")
    agent = Config.model_validate(
        read_yaml(str(cfg.runtime_conf_path))
    ).character_config.agent_config
    provider = agent.agent_settings.basic_memory_agent.llm_provider
    options = getattr(agent.llm_configs, provider).model_dump()
    options.pop("interrupt_method", None)
    create = StatelessLLMFactory.create_llm
    call = MCPClient.call_tool
    evidence = []
    received = []
    clock_attempts = []
    isolation_checks = []
    limited = False

    async def clock(client, server_name, tool_name, tool_args, **kwargs):
        if (server_name, tool_name, tool_args) != (
            "kuro-web",
            "get_current_time",
            {"timezone": "Asia/Taipei"},
        ):
            raise AssertionError("Only the isolated clock query is in scope")
        clock_attempts.append(tool_name)
        result = await call(client, server_name, tool_name, tool_args, **kwargs)
        assert result.result_received and not result.is_error
        evidence.append(
            re.search(
                r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+\+08:00", str(result.text_blocks)
            ).group()
        )
        return result

    async def no_audio_repair(lane, **kwargs):
        return lane

    class Probe(PersonaJourney):
        def create_model(self, system_prompt, **kwargs):
            llm = create(llm_provider=provider, system_prompt=system_prompt, **options)
            assert (
                llm.model == "gpt-6-luna"
                and llm._uses_responses
                and llm._responses_reasoning_effort == "none"
            )
            llm.client = llm.client.with_options(max_retries=0)
            self.addAsyncCleanup(llm.client.close)
            send = llm.client.responses.create

            async def observe(**body):
                nonlocal limited
                if limited:
                    raise RuntimeError("usage limit")
                ctx = self.active
                uid = ctx.character_config.conf_uid
                assert body["store"] is False
                assert ctx.persona.static_text in body["instructions"]
                forbidden = (
                    ["PRIVATE_yumi"]
                    if uid == "kuro_01"
                    else ["PRIVATE_kuro", *evidence]
                )
                isolated = all(token not in str(body) for token in forbidden)
                isolation_checks.append(isolated)
                assert isolated
                assert ("PRIVATE_kuro" if uid == "kuro_01" else "PRIVATE_yumi") in str(
                    body
                )
                assert bool(body.get("tools")) == (uid == "kuro_01")
                try:
                    stream = await send(**body)
                except Exception as exc:
                    limited = getattr(exc, "status_code", None) == 429
                    raise
                received.append(
                    (uid, bool(evidence and evidence[-1] in str(body["input"])))
                )
                return stream

            llm.client.responses.create = observe
            return llm

        async def exercise(self):
            await self.select("kuro")
            for key, question in (
                (
                    "kuro",
                    "請用 kuro_discover 載入 kuro-web 的 get_current_time，再用它讀取 Asia/Taipei。只照抄工具回傳的完整 ISO 時間，保留微秒與時區。",
                ),
                (
                    "yumi",
                    "不用工具。這是測試，結果還沒確認。我累了，請簡短回應，保留未確認的狀態。",
                ),
            ):
                if key == "yumi":
                    await self.switch(key)
                self.check_role(key)
                uid = key + "_01"
                start = len(received)
                first_clock = len(clock_attempts)
                first_value = len(evidence)
                first_check = len(isolation_checks)
                answer = await single.process_single_conversation(
                    self.active, self.socket.send_text, "active", question
                )
                if limited:
                    raise RuntimeError("usage limit")
                rows = history.get_history(uid, self.threads[key], strict=True)
                clocks = evidence[first_value:]
                attempts = len(clock_attempts) - first_clock
                forbidden = (
                    ["PRIVATE_yumi"]
                    if key == "kuro"
                    else ["PRIVATE_kuro", *evidence[:first_value]]
                )
                checks = isolation_checks[first_check:]
                isolated = (
                    bool(checks)
                    and all(checks)
                    and all(
                        token not in answer and token not in rows[-1]["content"]
                        for token in forbidden
                    )
                )
                self.assertTrue(isolated)
                self.assertEqual(attempts, len(clocks))
                if key == "yumi":
                    self.assertEqual(attempts, 0)
                persisted = (
                    bool(answer)
                    and rows[-1]["content"] == answer
                    and rows[-1]["name"] == self.active.character_config.character_name
                )
                fact = (
                    (
                        bool(clocks)
                        and clocks[-1] in answer
                        and (uid, True) in received[start:]
                    )
                    if key == "kuro"
                    else bool(
                        re.search("未確認|沒.*確認|還不能確定|尚未|未確定", answer)
                    )
                )
                print(
                    json.dumps(
                        dict(
                            uid=uid,
                            model="gpt-6-luna",
                            effort="none",
                            digest=self.active.persona.content_digest,
                            requests=len(received) - start,
                            clock_calls=attempts,
                            clock=clocks[-1] if clocks else None,
                            isolated=isolated,
                            fact_preserved=fact,
                            history_match=persisted,
                            tools=self.active.tool_executor is not None,
                        )
                    ),
                    flush=True,
                )
                self.assertTrue(persisted and fact and len(received) > start)
            await self.switch("kuro")
            self.assertIn(evidence[-1], str(self.active.agent_engine._memory))
            print("Kuro history restored")

    with (
        patch.object(MCPClient, "call_tool", clock),
        patch(
            "open_llm_vtuber.conversations.speech_recovery.recover_speech_lane",
            no_audio_repair,
        ),
    ):
        result = unittest.TestResult()
        Probe("exercise").run(result)
        if limited:
            raise SystemExit("RATE_LIMIT")
        if not result.wasSuccessful():
            # Never dump provider configuration, credentials, or message bodies.
            for _, trace in result.errors + result.failures:
                print(
                    [
                        line.strip().split(", in ")[-1]
                        for line in trace.splitlines()
                        if line.startswith("  File ")
                    ][-5:],
                    trace.splitlines()[-1].split(":")[0],
                )
            raise SystemExit("probe failed")


if __name__ == "__main__":
    if sys.argv[1:] != ["--real-model"] or not __debug__:
        raise SystemExit("Pass --real-model to use the configured product provider")
    run()
